"""to_transcript(): the log -> what a person reads, and preview(): one line per event.

Grouped by speaker with gap markers, never by turn -- there is no turn.
"""
from __future__ import annotations

import json
from datetime import timedelta

GAP = timedelta(seconds=30)


def preview(e: dict, *, clip: int | None = 200) -> str:
    """One line for an event. Total over types: no type falls back to raw JSON,
    which is the one place the reference UI gives up.

    `clip` is for the inspector's one-line column. The transcript passes None,
    because a reader wants the whole message -- clipping it there truncated
    every answer mid-sentence, which read as a rendering bug rather than as
    the deliberate abbreviation it is in a list.
    """
    t, p = e["type"], (e.get("payload") or {})
    cut = (lambda s, n: s[:n] if clip else s)
    text = lambda: "".join(b.get("text", "") for b in p.get("content", []))
    if t in ("user.message", "agent.message"):
        return cut(text(), 200)
    if t == "agent.tool_use":
        return f"{p.get('name')} {cut(json.dumps(p.get('input') or {}), 120)}"
    if t == "agent.tool_result":
        return ("error: " if p.get("is_error") else "") + cut(text(), 160)
    if t == "span.model_request_end":
        u = p.get("model_usage") or {}
        return f"{u.get('input_tokens', 0)} in -> {u.get('output_tokens', 0)} out"
    if t in ("session.status_idle", "session.thread_status_idle"):
        sr = p.get("stop_reason") or {}
        ids = sr.get("event_ids")
        return sr.get("type", "") + (f" ({len(ids)} pending)" if ids else "")
    if t == "session.usage":
        u = p.get("usage") or {}
        return f"{u.get('input_tokens', 0)} in / {u.get('output_tokens', 0)} out cumulative"
    if t == "session.error":
        return (p.get("error") or {}).get("message", "")[:160]
    if t == "session.updated":
        return ", ".join(k for k, v in p.items() if v is not None) or "no change"
    if t == "agent.thinking":
        return "thinking"
    return ""


def to_transcript(events: list[dict]) -> list[dict]:
    """Speaker blocks with gap dividers. An unprocessed event is its own block,
    marked queued -- surfaced, never folded in as if it were sent."""
    out: list[dict] = []
    prev_at = None
    cur: dict | None = None
    # A model request's usage belongs to whatever it produced, so it is carried
    # forward onto the next agent item rather than shown as an event of its own.
    usage: dict | None = None
    for e in events:
        if e.get("processed_at") is None:
            out.append({"kind": "queued", "type": e["type"],
                        "preview": preview(e, clip=None)})
            continue
        if e["type"] == "session.error":
            cur = None
            out.append({"kind": "error", "at": e["processed_at"], "preview": preview(e)})
            continue
        if e["type"] == "session.status_terminated":
            cur = None
            out.append({"kind": "terminated", "at": e["processed_at"]})
            continue
        if e["type"] == "user.interrupt":
            # Its own marker: it has no speaker, so it was skipped, and a reader
            # saw a turn that simply stopped and a redirect from nowhere. Ends
            # the current block so what follows is visibly after it.
            cur = None
            out.append({"kind": "interrupted", "at": e["processed_at"]})
            continue
        speaker = {"user.message": "user"}.get(e["type"])
        if e["type"] in ("agent.message", "agent.tool_use", "agent.tool_result",
                         "agent.thinking"):
            speaker = "agent"
        if e["type"] == "span.model_request_end":
            usage = e.get("payload", {}).get("model_usage") or None
        if speaker is None:
            continue
        if prev_at and e["processed_at"] - prev_at > GAP:
            out.append({"kind": "gap", "seconds": (e["processed_at"] - prev_at).total_seconds()})
            cur = None
        prev_at = e["processed_at"]
        if cur is None or cur["speaker"] != speaker:
            cur = {"kind": "block", "speaker": speaker, "at": e["processed_at"], "items": []}
            out.append(cur)
        item = {"type": e["type"], "id": e["id"], "preview": preview(e, clip=None)}
        if usage and speaker == "agent":
            item["usage"] = usage
            usage = None
        cur["items"].append(item)
    return out
