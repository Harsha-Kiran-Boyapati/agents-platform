"""Keep a blocking activity alive.

`call_model` and `run_tool` set `heartbeat_timeout=30s` (see `workflows.py`) so a worker
that dies mid-call is noticed in seconds rather than at the end of the two-minute cap.
But Temporal only counts a heartbeat the activity *sends*; nothing sends one for us, and
both activities spend their time blocked in a call that cannot. So any request or command
that ran past thirty seconds was declared dead, retried, and killed again.

Short calls hid it. A model asked to write a long answer -- a month of categorised
transactions, say -- does not finish in thirty seconds.

`heartbeating()` sends the heartbeats from a second thread for as long as the block runs.
The thread exists only to say "still here", so it stops the moment the call returns, and
it stops on its own if the worker goes: a dead process sends nothing, which is the point.
"""
from __future__ import annotations

import contextlib
import contextvars
import threading

from temporalio import activity

EVERY = 10.0     # seconds; a third of the 30s timeout, so two can be lost


@contextlib.contextmanager
def heartbeating(every: float | None = None):
    """Heartbeat the current activity until the block exits.

    Outside an activity -- a test calling `call_model` directly -- it does nothing.
    """
    every = EVERY if every is None else every
    if not activity.in_activity():
        yield
        return
    ctx = contextvars.copy_context()      # the heartbeat finds its activity through this
    stop = threading.Event()

    def beat():
        while not stop.wait(every):
            try:
                ctx.run(activity.heartbeat)
            except Exception:             # the activity is over or cancelled; nothing to keep alive
                return

    t = threading.Thread(target=beat, name="heartbeat", daemon=True)
    t.start()
    try:
        yield
    finally:
        stop.set()
        t.join(timeout=2)
