"""Drives one turn. The only place that knows both the harness and the store.

    claim the lease -> status_running -> apply queued input -> step()
    -> usage -> status_idle -> release

Events are durable before anything streams them: a client that saw an event
the table does not have is unrecoverable, the reverse is a reconnect.
"""
from __future__ import annotations

import os
import socket
import threading

from harness import loop
from harness.tools import Registry
from store import events as log
from store import sessions
from sandbox import local
from tools.bash import Bash

OWNER = f"{socket.gethostname()}:{os.getpid()}"


def _tools_for(session: dict) -> Registry:
    return Registry([Bash(session["sandbox_id"] or session["id"])])


class _Heartbeat:
    """Keeps the lease alive while a tool runs.

    `emit` alone is not enough: it fires before a tool call and after it, so a
    tool that outlives the lease lets the sweeper reclaim the session and run
    the same command twice -- the exact double execution the lease exists to
    prevent.
    """

    def __init__(self, session_id: str, owner: str, every: float):
        self._args = (session_id, owner)
        self._every = every
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.wait(self._every):
            try:
                sessions.heartbeat(*self._args)
            except Exception:
                return

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()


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


def run_turn(session_id: str, model_call=None) -> str:
    """Claim and drive. Used directly by tests and the sweeper."""
    return drive(session_id, model_call) if start_turn(session_id) else "busy"


def _apply_input(session_id: str, tid: str) -> None:
    """Mark queued input as processed -- but stop at a user.interrupt.

    Applying everything up front was a bug: it consumed the interrupt before the
    loop could observe it, so the follow-up message merged into the same period.
    An interrupt has to stay queued until the loop reaches a safe point, which is
    what lets it end the period it was meant to stop.
    """
    for q in log.pending(session_id):
        if q["type"] == "user.interrupt":
            return
        log.mark_processed(q["id"], session_id, tid)


def _claim_interrupt(session_id: str, tid: str) -> bool:
    """Marking it processed is what puts it in the log, in order. Its position is
    the disambiguation -- no run-id set, nothing to race."""
    q = log.pending(session_id)
    if q and q[0]["type"] == "user.interrupt":
        log.mark_processed(q[0]["id"], session_id, tid)
        return True
    return False


def drive_and_drain(session_id: str, max_turns: int = 10, model_call=None) -> str:
    """Drive the claimed turn, then keep going while input is still queued.

    This is what makes interrupt-then-redirect work in one call: the interrupt
    ends the turn, and the follow-up message -- queued behind it -- starts the
    next one.
    """
    stop = drive(session_id, model_call)
    for _ in range(max_turns - 1):
        if not start_turn(session_id):
            break
        stop = drive(session_id, model_call)
    return stop


def drive(session_id: str, model_call=None) -> str:
    """Advance a claimed session to idle. Assumes the lease is already held.

    `model_call` is injected so the whole worker -- lease, bracketing, interrupt
    draining, recovery -- is testable without the network. A test that drives a
    real model is testing the model's mood, not the worker.
    """
    s = sessions.get(session_id)
    thread = sessions.primary_thread(session_id)
    tid = thread["id"]
    agent = s["agent_snapshot"]

    class LeaseLost(RuntimeError):
        """Fencing. Without this a turn that outlives its lease keeps writing
        while a second worker, having legitimately claimed the session, writes
        too -- two workers interleaving events in one log."""

    def emit(type_, **payload):
        if not sessions.heartbeat(session_id, OWNER):
            raise LeaseLost(session_id)
        return log.append(session_id, type_, thread_id=tid, **payload)

    # Checked before the try: this path returns, and a return inside the try
    # would run the finally's normal-completion branch and reset the status to
    # idle -- which is exactly the bug the sandbox test caught.
    if s["sandbox_id"] and not local.alive(s["sandbox_id"]):
        # the conversation survived, the files did not. Saying so beats silently
        # starting an empty box under a history that assumes otherwise.
        emit("session.error", error={
            "type": "sandbox_unavailable",
            "message": f"sandbox {s['sandbox_id']} is gone; its files are lost",
            "retry_status": {"type": "terminal"}})
        emit("session.thread_status_terminated", session_thread_id=tid)
        emit("session.status_terminated")
        sessions.release(session_id, "terminated")
        return "error"

    stop = "end_turn"
    try:
        emit("session.status_running")
        emit("session.thread_status_running", agent_name=agent["name"],
             session_thread_id=tid)
        _apply_input(session_id, tid)

        interrupted = {"hit": False}

        def check() -> bool:
            if interrupted["hit"]:
                return True
            # no emit(): mark_processed is what places the queued interrupt in
            # the log, so emitting here would double it
            interrupted["hit"] = _claim_interrupt(session_id, tid)
            return interrupted["hit"]

        with _Heartbeat(session_id, OWNER, sessions.LEASE_SECONDS / 3):
            kw = {"model_call": model_call} if model_call else {}
            stop = loop.step(agent=agent, events=log.read(session_id),
                             tools=_tools_for(s), emit=emit, interrupted=check, **kw)
    except LeaseLost:
        # Say nothing and touch nothing: the session belongs to someone else now,
        # and writing an error would corrupt their turn. Set stop first -- the
        # finally below runs on the way out and would otherwise try to emit.
        stop = "lease_lost"
        return "lease_lost"
    except Exception as e:
        stop = "error"
        emit("session.error", error={"type": "worker_failed", "message": str(e)[:500],
                                     "retry_status": {"type": "terminal"}})
    finally:
        if stop == "lease_lost":
            return "lease_lost"
        # the reference has no interrupt-specific stop reason: an interrupted
        # period ends with end_turn, same as one that finished on its own
        reason = {"type": "end_turn" if stop in ("end_turn", "stop", "interrupted")
                  else "max_steps_reached" if stop == "max_steps" else stop}
        if stop == "error":
            emit("session.thread_status_terminated", session_thread_id=tid)
            emit("session.status_terminated")
            sessions.release(session_id, "terminated")
        else:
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
    totals = {"input_tokens": tin, "output_tokens": tout}
    sessions.set_usage(session_id, totals)
    return totals
