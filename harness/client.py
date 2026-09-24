"""One model call. Canonical blocks in, canonical blocks out.

The log stores Anthropic-shaped content blocks (it mirrors that contract);
the wire here is OpenRouter's OpenAI-shaped chat/completions. The
translation lives in this file and nowhere else, so swapping providers
touches one module.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field

URL = "https://openrouter.ai/api/v1/chat/completions"
RETRYABLE = {408, 409, 429, 500, 502, 503, 504}
DEFAULT_MODEL = "meta/muse-spark-1.3-contributor"


def api_key() -> str:
    # ANTHROPIC_AUTH_TOKEN holds an sk-or- key in this environment.
    k = os.environ.get("OPENROUTER_API_KEY", "")
    if not k:
        alt = os.environ.get("ANTHROPIC_AUTH_TOKEN", "")
        if alt.startswith("sk-or-"):
            k = alt
    if not k:
        raise RuntimeError("no OpenRouter key: set OPENROUTER_API_KEY")
    return k


class ModelError(RuntimeError):
    """Carries whether retrying could help, so the layer above can decide
    between `rescheduled` and a terminal `session.error`."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status
        self.retryable = status in RETRYABLE if status else True
        low = message.lower()
        # fixable by compacting, unlike other 400s
        self.overflow = any(k in low for k in
                            ("context_length", "context length", "too many tokens",
                             "maximum context", "prompt is too long"))


@dataclass
class Reply:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)   # {call_id, name, input}
    stop_reason: str = "end_turn"                          # end_turn | tool_use | max_tokens
    usage: dict = field(default_factory=dict)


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


def call(messages: list[dict], tools: list[dict], model: str = DEFAULT_MODEL,
         max_tokens: int = 1024, timeout: float = 90.0) -> Reply:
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
        raise ModelError(f"model {e.code}: {e.read()[:300].decode(errors='replace')}",
                         e.code) from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise ModelError(f"model unreachable: {e}", None) from None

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
    u = data.get("usage") or {}
    return Reply(text=msg.get("content") or "", tool_calls=calls,
                 stop_reason="tool_use" if calls else stop,
                 usage={"input_tokens": u.get("prompt_tokens", 0),
                        "output_tokens": u.get("completion_tokens", 0)})
