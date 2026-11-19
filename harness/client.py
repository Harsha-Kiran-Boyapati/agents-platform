"""One model call. Canonical blocks in, canonical blocks out.

The log stores Anthropic-shaped content blocks (it mirrors that contract);
the wire here is OpenRouter's OpenAI-shaped chat/completions. The
translation lives in this file and nowhere else, so swapping providers
touches one module.

This file also owns the failure taxonomy. There are four kinds, because
there are four things the runtime can do about them -- if two produced the
same action they would be one class.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "meta/muse-spark-1.3-contributor"

# The output ceiling, not a target. It was a hard-coded 1024, and a reasoning
# model spends output tokens on thinking before the first word of the answer: on
# the live deployment one asked "what was the code word?" used 1058 and returned
# nothing, ending the turn `max_tokens` with no message and no error. A ceiling
# only costs what is generated, so the safe direction to be wrong in is high.
# An agent overrides it with `model.max_tokens`.
DEFAULT_MAX_TOKENS = int(os.environ.get("PLATFORM_MAX_TOKENS", "8192"))
RETRY_AFTER_MAX = 120.0


def api_key() -> str:
    k = os.environ.get("OPENROUTER_API_KEY", "")
    if not k:
        raise RuntimeError("no OpenRouter key: set OPENROUTER_API_KEY")
    return k


# ---- the taxonomy -----------------------------------------------------------

class HarnessError(RuntimeError):
    """Base. Carries the status so a log line can say what actually happened."""

    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


class ModelUnavailable(HarnessError):
    """Transient. The runtime may wait and call step() again.

    `retry_after` is the provider's own instruction when it sent one; honouring
    it beats guessing. `maybe_charged` marks the case where the request very
    likely consumed tokens we will never see -- a timeout after generation --
    so the runtime can decline to pay for it twice.
    """

    def __init__(self, message, *, status=None, retry_after=None, maybe_charged=False):
        super().__init__(message, status=status)
        self.retry_after = retry_after
        self.maybe_charged = maybe_charged


class ContextOverflow(HarnessError):
    """The request did not fit. Not retryable as-is, but fixable: the runtime
    compacts and steps again."""


class ModelRejected(HarnessError):
    """The request itself is bad or refused -- malformed, or content policy.
    Retrying re-fails identically. Terminal, and the user should see why."""


class BudgetReached(HarnessError):
    """The session has spent its ceiling. Not a failure: the reference makes
    `budget_reached` a stop reason, so a turn that hits it ends normally and the
    session goes idle, resumable if the ceiling is raised."""


class NotConfirmed(HarnessError):
    """A gated call was dispatched before a human answered it. A scheduling bug,
    not a user-facing condition -- the workflow is supposed to pause instead."""


class ProviderError(HarnessError):
    """Our account or configuration is broken: bad key, no credits, unknown
    model, no provider meeting our routing constraints. Terminal, and
    operator-facing -- this must never render to a user as "your request was
    rejected", because it was not their request that failed."""


# 503 is "no provider meets your routing requirements" -- a configuration
# constraint, not a blip, so retrying the identical request re-fails.
PROVIDER_STATUS = {401, 402, 404, 503}
UNAVAILABLE_STATUS = {408, 425, 429, 500, 502, 504}
OVERFLOW_PHRASES = ("context_length", "context length", "too many tokens",
                    "maximum context", "prompt is too long")


def classify(status: int | None, message: str,
             retry_after: float | None = None) -> HarnessError:
    low = message.lower()
    if status is None:
        # unreachable or timed out: we may well have been billed for a
        # completion we never received, which is why this is not a free retry
        return ModelUnavailable(message, retry_after=retry_after, maybe_charged=True)
    if status in PROVIDER_STATUS:
        return ProviderError(message, status=status)
    if status in UNAVAILABLE_STATUS:
        return ModelUnavailable(message, status=status, retry_after=retry_after)
    if status == 400 and any(k in low for k in OVERFLOW_PHRASES):
        return ContextOverflow(message, status=status)
    if 400 <= status < 500:
        return ModelRejected(message, status=status)
    return ModelUnavailable(message, status=status, retry_after=retry_after)


def _retry_after(headers) -> float | None:
    try:
        v = headers.get("Retry-After") if headers else None
        return min(float(v), RETRY_AFTER_MAX) if v else None
    except (AttributeError, TypeError, ValueError):
        return None


# ---- the wire ---------------------------------------------------------------

@dataclass
class Reply:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)   # {call_id, name, input}
    stop_reason: str = "end_turn"                          # end_turn | tool_use | max_tokens
    usage: dict = field(default_factory=dict)
    model: str = ""            # which model ACTUALLY answered, which routing makes
    provider: str = ""         # unrecoverable from the agent snapshot
    generation_id: str = ""    # the provider's handle, for reconciling our sum
                               # against their invoice


def _to_wire(messages: list[dict]) -> list[dict]:
    """Canonical -> OpenAI. Note the asymmetry: Anthropic wants N tool results
    in ONE user message, OpenAI wants one `tool` message each. The log keeps
    the canonical form; this splits."""
    out = []
    for m in messages:
        role, content = m["role"], m["content"]
        if role == "system":
            out.append({"role": "system", "content": content})
        elif role == "user":
            results = [b for b in content if b["type"] == "tool_result"]
            if results:
                for b in results:
                    out.append({"role": "tool", "tool_call_id": b["call_id"],
                                "content": b["text"]})
            text = "".join(b["text"] for b in content if b["type"] == "text")
            if text:
                out.append({"role": "user", "content": text})
        else:
            text = "".join(b["text"] for b in content if b["type"] == "text")
            calls = [b for b in content if b["type"] == "tool_use"]
            msg = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = [
                    {"id": b["call_id"], "type": "function",
                     "function": {"name": b["name"], "arguments": json.dumps(b["input"])}}
                    for b in calls]
            out.append(msg)
    return out


def _usage(u: dict) -> dict:
    """Keep the cache breakdown and, above all, the provider's own `cost`.

    We do not price tokens ourselves. OpenRouter returns the exact USD it
    charged for this request -- correct per provider, correct after a price
    change, and correct when routing sent the request somewhere we did not
    expect. A rates table of our own would be a second, staler answer to a
    question the response already answers.

    `cost` is carried as a STRING. It arrives as a JSON float (7.3e-06), and
    money that round-trips through binary floating point stops adding up.
    """
    d = u.get("prompt_tokens_details") or {}
    out = {"input_tokens": u.get("prompt_tokens", 0),
           "output_tokens": u.get("completion_tokens", 0)}
    for src, dst in (("cached_tokens", "cached_input_tokens"),
                     ("cache_write_tokens", "cache_write_input_tokens")):
        if d.get(src):
            out[dst] = d[src]
    if u.get("cost") is not None:
        out["cost"] = repr(u["cost"]) if isinstance(u["cost"], float) else str(u["cost"])
        out["currency"] = "USD"
    return out


def call(messages: list[dict], tools: list[dict], model: str = DEFAULT_MODEL,
         max_tokens: int = DEFAULT_MAX_TOKENS, timeout: float = 90.0) -> Reply:
    body = {"model": model, "messages": _to_wire(messages), "max_tokens": max_tokens}
    if tools:
        body["tools"] = [{"type": "function",
                          "function": {"name": t["name"], "description": t.get("description", ""),
                                       "parameters": t["input_schema"]}} for t in tools]
    req = urllib.request.Request(
        URL, data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise classify(e.code, f"model {e.code}: {e.read()[:300].decode(errors='replace')}",
                       _retry_after(e.headers)) from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise classify(None, f"model unreachable: {e}") from None

    choice = data["choices"][0]
    msg = choice.get("message", {})
    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function", {})
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {"_raw": fn.get("arguments")}
        calls.append({"call_id": tc.get("id"), "name": fn.get("name"), "input": args})
    finish = choice.get("finish_reason") or "stop"
    stop = {"tool_calls": "tool_use", "length": "max_tokens"}.get(finish, "end_turn")
    return Reply(text=msg.get("content") or "", tool_calls=calls,
                 stop_reason="tool_use" if calls else stop,
                 usage=_usage(data.get("usage") or {}),
                 model=data.get("model") or model,
                 provider=data.get("provider") or "",
                 generation_id=data.get("id") or "")


GENERATION_URL = "https://openrouter.ai/api/v1/generation"


def generation(generation_id: str, timeout: float = 20.0) -> dict | None:
    """What the provider says it charged for one request.

    The authority for reconciliation. Our own number is recorded at emit time
    from the same response, so this is not re-deriving it -- it is asking the
    party that sends the invoice whether the log agrees with their ledger.

    None when the id is unknown, which is a real finding rather than an error:
    a charge we recorded against a generation the provider has never heard of
    is the exact discrepancy this exists to surface.
    """
    req = urllib.request.Request(
        f"{GENERATION_URL}?id={urllib.parse.quote(generation_id)}",
        headers={"Authorization": f"Bearer {api_key()}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return (json.loads(r.read()) or {}).get("data")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
