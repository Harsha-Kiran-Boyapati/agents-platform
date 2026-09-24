"""Drives one turn. The only place that knows both the harness and the store.

    claim the lease -> status_running -> apply queued input -> step()
    -> usage -> status_idle -> release

Events are durable before anything streams them: a client that saw an event
the table does not have is unrecoverable, the reverse is a reconnect.
"""
from __future__ import annotations

import os
import socket

from harness import loop
from harness.tools import Registry
from store import events as log
from store import sessions
from tools.bash import Bash

OWNER = f"{socket.gethostname()}:{os.getpid()}"


def _tools_for(session: dict) -> Registry:
    return Registry([Bash(session["sandbox_id"] or session["id"])])


def start_turn(session_id: str) -> bool:
    """Claim the session, synchronously. The caller then drives it -- in a
    background thread, or inline. Claiming here and not in the worker thread is
    what lets `POST /v1/sessions` return `running`, as the reference does."""
    s = sessions.get(session_id)
    if s is None:
        raise KeyError(session_id)
    if s["archived_at"]:
        raise PermissionError("session is archived")
    if not log.pending(session_id):
        return False
    return sessions.claim(session_id, OWNER)


def run_turn(session_id: str) -> str:
    """Claim and drive. Used directly by tests and the sweeper."""
    return drive(session_id) if start_turn(session_id) else "busy"


def drive(session_id: str) -> str:
    """Advance a claimed session to idle. Assumes the lease is already held."""
    s = sessions.get(session_id)
    thread = sessions.primary_thread(session_id)
    tid = thread["id"]
    agent = s["agent_snapshot"]

    def emit(type_, **payload):
        sessions.heartbeat(session_id, OWNER)
        return log.append(session_id, type_, thread_id=tid, **payload)

    stop = "end_turn"
    try:
        emit("session.status_running")
        emit("session.thread_status_running", agent_name=agent["name"],
             session_thread_id=tid)
        for q in log.pending(session_id):
            log.mark_processed(q["id"], session_id, tid)

        stop = loop.step(agent=agent, events=log.read(session_id), tools=_tools_for(s),
                         emit=emit)
    except Exception as e:
        stop = "error"
        emit("session.error", error={"type": "worker_failed", "message": str(e)[:500],
                                     "retry_status": {"type": "terminal"}})
    finally:
        reason = {"type": "end_turn" if stop in ("end_turn", "stop") else stop}
        if stop == "error":
            emit("session.thread_status_terminated", session_thread_id=tid)
            emit("session.status_terminated")
            sessions.release(session_id, "terminated")
        else:
            usage = sessions.get(session_id)["usage"]
            emit("session.thread_status_idle", agent_name=agent["name"],
                 session_thread_id=tid, stop_reason=reason)
            emit("session.usage", usage=_totals(session_id))
            emit("session.status_idle", stop_reason=reason)
            sessions.release(session_id, "idle")
    return stop


def _totals(session_id: str) -> dict:
    tin = tout = 0
    for e in log.read(session_id, types=["span.model_request_end"]):
        u = (e["payload"] or {}).get("model_usage") or {}
        tin += u.get("input_tokens", 0)
        tout += u.get("output_tokens", 0)
    sessions.add_usage(session_id, 0, 0)
    return {"input_tokens": tin, "output_tokens": tout}
