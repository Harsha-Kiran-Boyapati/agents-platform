"""to_messages(): the event log -> the model's input.

The lossless projection. Because the log is the source of truth this is the
only path from state to a model call, so anything it drops is gone.

Three rules the reference forced (docs/VERIFICATION.md):
  - events with processed_at NULL are skipped: they never happened
  - N tool_result events regroup into ONE user message
  - grouping is by the run of tool_use events, never by span boundaries
"""
from __future__ import annotations

ROLE = {
    "user.message": "user",
    "agent.message": "assistant",
    "agent.tool_use": "assistant",
    "agent.tool_result": "user",
}


def to_messages(agent: dict, events: list[dict]) -> list[dict]:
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
            text = "".join(b.get("text", "") for b in p.get("content", []))
            blocks.append({"type": "tool_result", "call_id": p.get("call_id") or p.get("tool_use_id"),
                           "text": text, "is_error": bool(p.get("is_error"))})
    flush()
    return msgs
