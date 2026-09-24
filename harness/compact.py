"""Compaction: when the projected request outgrows the context window.

The measurement is not an estimate. The last `span.model_request_end` carries
`input_tokens` -- exactly what the provider counted for the request we just
sent -- so the trigger reads a fact out of the log rather than running a
tokenizer that would drift per provider.
"""
from __future__ import annotations

from typing import Callable

from . import client

DEFAULT_WINDOW = 32_000
THRESHOLD = 0.7          # compact once a request passes this share of the window
KEEP_TAIL = 6            # recent events replayed verbatim, never summarised
KEEP_RESULTS = 3         # tool results kept in full; older ones are cleared
CLEARED = "[tool result cleared to reclaim context]"

# A sectioned summary, not prose. Prose summaries lose exactly the things an
# agent needs next -- the path it was editing, the command that failed, the step
# it had not done yet -- because they read as narrative rather than state.
PROMPT = """You are compacting an agent's conversation so it can continue with a
smaller context. Write a dense summary under these headings, omitting any that
have no content. Preserve identifiers exactly: paths, commands, ids, versions.

## Task
What the user originally asked for, in their terms.
## Decisions
Choices made and why, including ones rejected.
## Files and state
Paths created or changed, and what is in them now.
## Commands run
Each command and its outcome. Failures matter more than successes.
## Outstanding
What is not done, what is blocked, what was promised.
## Next step
The single most immediate action.

Do not add commentary about summarising. Do not pad."""


def last_request_tokens(events: list[dict]) -> int:
    for e in reversed(events):
        if e["type"] == "span.model_request_end":
            return ((e["payload"] or {}).get("model_usage") or {}).get("input_tokens", 0)
    return 0


def window_for(agent: dict) -> int:
    return (agent.get("model") or {}).get("context_window") or DEFAULT_WINDOW


def should_compact(agent: dict, events: list[dict]) -> bool:
    return last_request_tokens(events) > window_for(agent) * THRESHOLD


def clearable_results(events: list[dict]) -> list[dict]:
    """Old tool results, oldest first, excluding the most recent KEEP_RESULTS.

    Tier one, and usually enough. In a coding agent tool output dominates the
    token count -- one `cat` of a large file can outweigh every message around
    it -- so dropping old results reclaims more than summarising prose does, at
    no model cost and with no loss of conversational structure.
    """
    results = [e for e in events
               if e["type"] == "agent.tool_result" and e.get("processed_at")
               and not (e["payload"] or {}).get("cleared")]
    return results[:-KEEP_RESULTS] if len(results) > KEEP_RESULTS else []


def clear_results(*, events: list[dict], emit: Callable[..., dict],
                  keep_bytes: int = 0) -> int:
    """Replace old tool results with a placeholder.

    The result EVENT is not rewritten -- the log is immutable. A
    `agent.tool_result_cleared` event marks it, and the projection substitutes
    the placeholder. So the original output is still in the table, which is the
    same bargain compaction makes.
    """
    n = 0
    for e in clearable_results(events):
        text = "".join(b.get("text", "") for b in (e["payload"] or {}).get("content", []))
        if len(text) <= keep_bytes:
            continue
        mark = emit("agent.tool_result_cleared", tool_use_id=(e["payload"] or {}).get("tool_use_id"),
                    cleared_event_id=e["id"], reclaimed_chars=len(text))
        events.append(mark)
        n += 1
    return n


def _safe_cut(eligible: list[dict]) -> dict | None:
    """Pick a cut that cannot orphan a tool result.

    Cutting between an `agent.tool_use` and its `agent.tool_result` leaves the
    tail starting with an unanswered result, which both wire formats reject. So
    walk back from the nominal cut to a point with no open tool calls -- the
    same pair-integrity rule the log itself lives by.
    """
    if len(eligible) <= KEEP_TAIL + 1:
        return None
    for i in range(len(eligible) - KEEP_TAIL - 1, -1, -1):
        tail = eligible[i + 1:]
        opened = {e["id"] for e in tail if e["type"] == "agent.tool_use"}
        answered = {(e["payload"] or {}).get("tool_use_id") for e in tail
                    if e["type"] == "agent.tool_result"}
        if not (answered - opened):          # no result in the tail lacks its use
            return eligible[i]
    return None


def reduce(*, agent: dict, events: list[dict], emit: Callable[..., dict],
           model_call: Callable | None = None) -> str:
    """Reclaim context, cheapest first.

    1. clear old tool results -- free, structure-preserving, usually enough
    2. summarise the head -- one model call, loses detail

    Returns which tier fired, so the caller can tell a free win from a paid one.
    """
    if clear_results(events=events, emit=emit):
        return "cleared_tool_results"
    return "summarised" if compact(agent=agent, events=events, emit=emit,
                                   model_call=model_call) else "nothing_to_do"


def compact(*, agent: dict, events: list[dict], emit: Callable[..., dict],
            model_call: Callable | None = None) -> dict | None:
    """Summarise everything but the tail, and append the marker.

    Returns the compaction event, or None when there is nothing worth folding.
    The summary is a model call, so it gets its own span -- otherwise its cost
    vanishes into overhead instead of landing in session.usage.
    """
    from projections import messages as projection

    call = model_call or client.call
    eligible = [e for e in events
                if e.get("processed_at") and e["type"] in projection.ROLE]
    through = _safe_cut(eligible)
    if through is None:
        return None

    head = [e for e in events if e.get("processed_at")
            and e["processed_at"] <= through["processed_at"]]
    msgs = projection.to_messages({"system": PROMPT}, head)

    emit("span.model_request_start")
    try:
        reply = call(msgs + [{"role": "user", "content": [
            {"type": "text", "text": "Summarise the above."}]}], [],
            model=agent["model"]["id"])
    except Exception as e:
        emit("span.model_request_end", is_error=True)
        emit("session.error", error={"type": "compaction_failed",
                                    "message": str(e)[:300],
                                    "retry_status": {"type": "terminal"}})
        return None
    emit("span.model_request_end", is_error=False,
         model_usage={"input_tokens": reply.usage.get("input_tokens", 0),
                      "output_tokens": reply.usage.get("output_tokens", 0)})

    # The original request is pinned verbatim: it is the thing a summary is most
    # likely to drift from, and the thing the agent most needs to stay true to.
    first = next((e for e in eligible if e["type"] == "user.message"), None)
    task = "".join(b.get("text", "") for b in (first["payload"] or {}).get("content", [])
                   ) if first else ""

    return emit("agent.thread_context_compacted", through_event_id=through["id"],
                original_task=task[:2000],
                folded_events=len(head),        # auditable: what the fold covered
                content=[{"type": "text", "text": reply.text}])
