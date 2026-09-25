"""E2B: a real sandbox, so a tool's side effects land off this machine.

An instance lives for one turn. At the end of it the filesystem is snapshotted
and the container thrown away, and the next turn creates a new one seeded from
that snapshot. Measured: create 0.6s, snapshot 1.0s, create-from-snapshot 0.8s,
against turns that take seconds of model latency.

Nothing survives a turn except the filesystem, which is the whole point: there
is no long-lived box to leak, to expire, or to be found dead at the start of a
turn. A session owns a snapshot, not a machine.
"""
from __future__ import annotations

import os

# The ceiling on one turn's work, not on a session. A session's files survive
# between turns as a snapshot, so this only has to outlast the longest turn.
TURN_TIMEOUT_SECONDS = int(os.environ.get("E2B_SANDBOX_TIMEOUT", "900"))
MARKER = "PLATFORM_SANDBOX"


def _Sandbox():
    # imported lazily so the package is only required when this backend is the
    # one selected -- `local` must keep working with nothing installed
    from e2b_code_interpreter import Sandbox
    return Sandbox


def start(handle: str | None) -> str:
    """A fresh container, seeded from the session's snapshot when it has one.

    A handle that no longer resolves starts an empty box rather than raising.
    The conversation is intact and only the files are missing; that is something
    to tell the agent, not to end a session over.
    """
    S = _Sandbox()
    meta = {MARKER: "1"}
    if handle:
        try:
            return S.create(template=handle, timeout=TURN_TIMEOUT_SECONDS,
                            metadata=meta).sandbox_id
        except Exception:
            pass
    return S.create(timeout=TURN_TIMEOUT_SECONDS, metadata=meta).sandbox_id


def execute(instance: str, command: str, timeout: float = 30.0) -> tuple[str, bool]:
    try:
        sb = _Sandbox().connect(instance)
        r = sb.commands.run(command, timeout=int(timeout))
    except Exception as e:
        # a failure to reach the sandbox is a tool error, not a crash: the agent
        # gets told and decides, which is what every other tool failure does
        return (f"sandbox error: {type(e).__name__}: {e}"[:2000], True)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return (out or f"(exit {r.exit_code}, no output)", r.exit_code != 0)


def close(instance: str) -> str | None:
    """Snapshot, then kill. `None` if the snapshot failed, so the caller keeps
    the previous handle rather than losing a session's files to a bad minute."""
    handle = None
    try:
        sb = _Sandbox().connect(instance)
        handle = sb.create_snapshot().snapshot_id
    except Exception:
        pass
    try:
        _Sandbox().connect(instance).kill()
    except Exception:
        pass        # already gone is the outcome we wanted
    return handle


def discard(handle: str) -> None:
    if not handle:
        return
    try:
        _Sandbox().delete_snapshot(handle)
    except Exception:
        pass
