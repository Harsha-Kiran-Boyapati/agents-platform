"""Finds abandoned turns and repairs them.

Order matters: close dangling pairs, THEN mark rescheduled, THEN let a worker
step again. A step() on an unclosed log builds an invalid request and fails in
a way that looks like a model error.

A dangling span is harmless -- to_messages ignores spans, so it never reaches
the model, and a trace showing it unclosed is the truth. A dangling
agent.tool_use is the real failure: the tool ran, with side effects, and the
message array is invalid until it is answered. We close it at-most-once and
let the agent decide whether to retry -- which is what the reference itself
does for a denied call.
"""
from __future__ import annotations

from store import events as log
from store import sessions


def close_dangling(session_id: str) -> int:
    n = 0
    for e in log.unanswered_tool_uses(session_id):
        log.append(session_id, "agent.tool_result", thread_id=e["thread_id"],
                   tool_use_id=e["id"], call_id=(e["payload"] or {}).get("call_id"),
                   is_error=True,
                   content=[{"type": "text", "text": "interrupted: worker restarted"}])
        n += 1
    return n


def sweep() -> list[dict]:
    """One pass. Returns what it repaired."""
    out = []
    for s in sessions.abandoned():
        sid = s["id"]
        closed = close_dangling(sid)
        log.append(sid, "session.status_rescheduled",
                   retry_status={"type": "retrying"}, closed_tool_calls=closed)
        sessions.release(sid, "idle")
        out.append({"session_id": sid, "closed_tool_calls": closed})
    return out


def run_forever(every: float = 10.0, stop: "threading.Event | None" = None) -> None:
    """The loop that makes recovery actually happen. A sweeper nobody calls is a
    function, not a safety net."""
    import threading
    import traceback
    stop = stop or threading.Event()
    while not stop.wait(every):
        try:
            for r in sweep():
                print(f"[sweeper] recovered {r['session_id']} "
                      f"(closed {r['closed_tool_calls']} tool calls)", flush=True)
        except Exception:
            traceback.print_exc()
