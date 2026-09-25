"""E2B: a real sandbox, so a tool's side effects land off this machine.

Swaps in for `local` wholesale. The module-level functions are the contract in
`sandbox/__init__.py` and nothing above `tools/` knows which one is loaded.

Why this exists: `local` runs `shell=True` on the host, so behind a public URL
anyone who can send a message gets the model to run shell as the application
user. Scrubbing the environment (which `local` now does) removes the trivial
path and not the real one. This removes the real one.

The id we return is E2B's, stored in `sessions.sandbox_id`, and everything after
provisioning reconnects by it. A sandbox therefore survives a worker dying, which
is the same property the event log has and for the same reason: the state is not
in the process.
"""
from __future__ import annotations

import os

# The ceiling on a turn, not on a session. A session's files survive idling
# because the box is PAUSED at the end of each turn, not because this is long --
# so this only has to outlast the work, and an abandoned running box stops
# costing money quickly.
IDLE_TIMEOUT_SECONDS = int(os.environ.get("E2B_SANDBOX_TIMEOUT", "900"))
MARKER = "PLATFORM_SANDBOX"


def _Sandbox():
    # imported lazily so the package is only required when this backend is the
    # one selected -- `local` must keep working with nothing installed
    from e2b_code_interpreter import Sandbox
    return Sandbox


def provision(sandbox_id: str) -> str:
    """Create a sandbox for a session. Returns E2B's id, not the one passed in.

    The caller's id goes into metadata so an orphan can be traced back to the
    session that leaked it, which is the only way to tell one abandoned sandbox
    from another when a bill arrives.
    """
    sb = _Sandbox().create(timeout=IDLE_TIMEOUT_SECONDS,
                           metadata={MARKER: "1", "session": sandbox_id})
    return sb.sandbox_id


def alive(sandbox_id: str) -> bool:
    """True while the sandbox exists, running or paused.

    `get_info`, not `connect().is_running()`. Connecting to a paused sandbox
    **resumes it**, so asking whether a box is alive used to wake it -- every
    turn paid a resume before deciding whether it needed one. `get_info` reads
    the state and leaves it alone.

    A paused sandbox is alive. Its filesystem is intact and the next `execute`
    resumes it; treating `paused` as dead is what would terminate a session that
    simply idled.
    """
    if not sandbox_id:
        return False
    try:
        state = getattr(_Sandbox().get_info(sandbox_id), "state", None)
        return str(getattr(state, "value", state)).lower() in ("running", "paused")
    except Exception:
        return False        # SandboxNotFoundException, or no network


def pause(sandbox_id: str) -> None:
    """Snapshot the filesystem and release the compute.

    `keep_memory=False`: the filesystem comes back, processes do not. That is
    the honest description of a gap in time, and it is what makes an
    indefinitely resumable session affordable -- a paused sandbox costs storage,
    a running one costs a machine.

    Measured at ~0.5s to pause and ~0.3s to resume, which is cheap enough to do
    at the end of every turn rather than on a timer.

    Best effort. Failing to pause costs money and loses nothing, so it must
    never fail a turn that has otherwise succeeded.
    """
    if not sandbox_id:
        return
    try:
        _Sandbox().connect(sandbox_id).pause(keep_memory=False)
    except Exception:
        pass


def execute(sandbox_id: str, command: str, timeout: float = 30.0) -> tuple[str, bool]:
    """Run a command. Returns (output, is_error), the shape `agent.tool_result`
    carries -- no exit code and no duration, because the reference's tool result
    carries neither.

    Reconnecting extends the sandbox's life, so a session that keeps working keeps
    its files without anything having to renew them on a timer.
    """
    try:
        sb = _Sandbox().connect(sandbox_id, timeout=IDLE_TIMEOUT_SECONDS)
        r = sb.commands.run(command, timeout=int(timeout))
    except Exception as e:
        # a failure to reach the sandbox is a tool error, not a crash: the agent
        # gets told and decides, which is what every other tool failure does
        return (f"sandbox error: {type(e).__name__}: {e}"[:2000], True)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return (out or f"(exit {r.exit_code}, no output)", r.exit_code != 0)


def destroy(sandbox_id: str) -> None:
    try:
        _Sandbox().connect(sandbox_id).kill()
    except Exception:
        pass        # already gone is the outcome we wanted
