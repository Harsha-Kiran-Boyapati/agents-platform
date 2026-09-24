"""drive(): the loop. The only place that knows both the harness and the store.

    claim the lease -> status_running -> apply queued input
    -> step() ... step() -> usage -> status_idle -> release

The agentic loop lives here rather than in `step()` because every decision it
makes is about a *session*: may we spend another request, has the user
interrupted, is the budget gone, should we compact first. None of those are
answerable from a messages array, and all of them need the store. Putting the
loop where it can see the session is what makes each attempt its own span,
makes the backoff interruptible, and keeps credits out of the harness's pure
half entirely.

Events are durable before anything streams them: a client that saw an event
the table does not have is unrecoverable, the reverse is a reconnect.
"""
from __future__ import annotations

import os
import random
import socket
import threading
import time
from typing import Callable

from sandbox import local
from store import events as log
from store import sessions
from tools import registry_for

from . import client, compact, step as step_mod

OWNER = f"{socket.gethostname()}:{os.getpid()}"

MAX_STEPS = 8          # a period that wants more than this is looping
MAX_ATTEMPTS = 3       # per model request, for transient failures
MAX_COMPACTIONS = 2    # compacting twice and still overflowing is not a size problem
BACKOFF = 1.5
JITTER = 0.3           # without it, every session retrying one outage marches in step


class LeaseLost(RuntimeError):
    """Fencing. Without this a turn that outlives its lease keeps writing
    while a second worker, having legitimately claimed the session, writes
    too -- two workers interleaving events in one log."""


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


def _sleep(seconds: float, interrupted: Callable[[], bool], tick: float = 0.2) -> None:
    """Back off without going deaf. A plain sleep sits between the two points
    where an interrupt can be observed, so honouring a provider's Retry-After --
    which can be a minute -- would make cancel do nothing for that long."""
    end = time.monotonic() + max(0.0, seconds)
    while True:
        left = end - time.monotonic()
        if left <= 0 or interrupted():
            return
        time.sleep(min(tick, left))


def _fail(emit, type_: str, e: Exception, retry: str) -> None:
    emit("session.error", error={"type": type_, "message": str(e)[:500],
                                 "retry_status": {"type": retry}})


def _advance(*, agent, events, tools, emit, model_call, interrupted, affordable) -> str:
    """Step until the model stops asking for tools, or something stops us.

    Each `except` is one row of the taxonomy in `client`, and each does a
    different thing -- which is the whole reason there are four of them.
    """
    steps = attempts = compactions = 0
    while steps < MAX_STEPS:
        if interrupted():
            return "interrupted"
        if not affordable():
            return "budget_reached"
        if compact.should_compact(agent, events):
            # cheapest first: clearing old tool results is free and usually enough
            compact.reduce(agent=agent, events=events, emit=emit, model_call=model_call)
        try:
            stop = step_mod.step(agent=agent, events=events, tools=tools, emit=emit,
                                 model_call=model_call, interrupted=interrupted)
        except client.ContextOverflow as e:
            compactions += 1
            if compactions > MAX_COMPACTIONS or compact.reduce(
                    agent=agent, events=events, emit=emit,
                    model_call=model_call) == "nothing_to_do":
                _fail(emit, "context_overflow", e, "terminal")
                return "error"
            continue
        except client.ModelUnavailable as e:
            attempts += 1
            # a timeout after generation was probably billed in full; retrying it
            # twice more pays twice more for the same tokens
            limit = 2 if e.maybe_charged else MAX_ATTEMPTS
            if attempts >= limit:
                _fail(emit, "model_request_failed", e, "exhausted")
                return "error"
            emit("session.status_rescheduled",
                 retry_status={"type": "retrying", "attempt": attempts},
                 maybe_charged=e.maybe_charged, message=str(e)[:200])
            _sleep(e.retry_after or BACKOFF ** attempts * (1 + random.random() * JITTER),
                   interrupted)
            continue
        except client.ProviderError as e:
            # our account or config, not the user's request -- so it must not
            # render to them as a rejection
            _fail(emit, "provider_unavailable", e, "terminal")
            return "error"
        except client.ModelRejected as e:
            _fail(emit, "model_request_failed", e, "terminal")
            return "error"
        steps += 1
        attempts = 0
        if stop != "tool_use":
            return stop
    return "max_steps"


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


def drive(session_id: str, model_call=None, affordable=None) -> str:
    """Advance a claimed session to idle. Assumes the lease is already held.

    `model_call` is injected so the whole worker -- lease, bracketing, interrupt
    draining, recovery -- is testable without the network. A test that drives a
    real model is testing the model's mood, not the worker.

    `affordable` is where credits enter, and the only place they do: checked
    between steps, so the harness never learns what a credit is.
    """
    s = sessions.get(session_id)
    thread = sessions.primary_thread(session_id)
    tid = thread["id"]
    agent = s["agent_snapshot"]
    call = model_call or client.call
    affordable = affordable or (lambda: True)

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
            stop = _advance(agent=agent, events=log.read(session_id),
                            tools=registry_for(s), emit=emit, model_call=call,
                            interrupted=check, affordable=affordable)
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
