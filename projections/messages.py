"""to_messages(): the event log -> the model's input.

The lossless projection. Because the log is the source of truth this is the
only path from state to a model call, so anything it drops is gone.

Three rules the reference forced (docs/VERIFICATION.md):
  - events with processed_at NULL are skipped: they never happened
  - N tool_result events regroup into ONE user message
  - grouping is by the run of tool_use events, never by span boundaries
"""
from __future__ import annotations

COMPACTED = "agent.thread_context_compacted"
CLEARED_MARK = "agent.tool_result_cleared"
CLEARED_TEXT = "[tool result cleared to reclaim context]"

ROLE = {
    "user.message": "user",
    "agent.message": "assistant",
    "agent.tool_use": "assistant",
    "agent.tool_result": "user",
}


def _fold_compaction(events: list[dict]) -> list[dict]:
    """Collapse everything a compaction event covers into its summary.

    The log is immutable, so compaction appends rather than rewrites: only the
    projection narrows. The dropped turns stay in the table, which is what makes
    "why did it forget that" a query instead of a mystery.

    The last compaction wins -- a later one subsumes an earlier one.
    """
    marks = [e for e in events if e["type"] == COMPACTED and e.get("processed_at")]
    if not marks:
        return events
    # by processed_at, not list position: taking marks[-1] assumed the caller
    # passed events in order, which only log.read() guarantees
    mark = max(marks, key=lambda e: e["processed_at"])
    through = (mark["payload"] or {}).get("through_event_id")
    ids = [e["id"] for e in events]
    if through in ids:
        cut = ids.index(through)
    elif mark["id"] in ids:
        # Fallback: a caller handed us a slice that starts after the cut point.
        # Cut at the mark rather than bailing out, so the summary is not
        # silently lost. read_for_model no longer produces this shape -- it
        # slices at through_event_id -- but a hand-built slice still can.
        cut = ids.index(mark["id"])
    else:
        return events
    p = mark["payload"] or {}
    blocks = []
    if p.get("original_task"):        # pinned verbatim; summaries drift from it
        blocks.append({"type": "text",
                       "text": f"[original request] {p['original_task']}"})
    blocks += p.get("content", [])
    summary = {"id": mark["id"], "type": "user.message",
               "processed_at": mark["processed_at"], "payload": {"content": blocks}}
    tail = [e for e in events[cut + 1:] if e["type"] != COMPACTED]
    return [summary] + tail


def _cleared_ids(events: list[dict]) -> set[str]:
    return {(e["payload"] or {}).get("cleared_event_id") for e in events
            if e["type"] == CLEARED_MARK}


def to_messages(agent: dict, events: list[dict]) -> list[dict]:
    events = _fold_compaction(events)
    cleared = _cleared_ids(events)
    msgs: list[dict] = []
    if agent.get("system"):
        msgs.append({"role": "system", "content": agent["system"]})

    role: str | None = None
    blocks: list[dict] = []

    def flush():
        nonlocal role, blocks
        if role and blocks:
            msgs.append({"role": role, "content": blocks})
        role, blocks = None, []

    for e in events:
        if e.get("processed_at") is None:      # never happened
            continue
        r = ROLE.get(e["type"])
        if r is None:                          # spans, status, usage: not conversation
            continue
        if r != role:
            flush()
            role = r
        p = e.get("payload") or {}
        if e["type"] in ("user.message", "agent.message"):
            blocks += [b for b in p.get("content", []) if b.get("type") == "text"]
        elif e["type"] == "agent.tool_use":
            blocks.append({"type": "tool_use", "call_id": p.get("call_id") or e["id"],
                           "name": p.get("name"), "input": p.get("input") or {}})
        else:
            text = (CLEARED_TEXT if e["id"] in cleared
                    else "".join(b.get("text", "") for b in p.get("content", [])))
            blocks.append({"type": "tool_result", "call_id": p.get("call_id") or p.get("tool_use_id"),
                           "text": text, "is_error": bool(p.get("is_error"))})
    flush()
    return msgs
