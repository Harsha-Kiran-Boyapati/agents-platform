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

# Kept long enough that a session idling between turns does not lose its files,
# short enough that an abandoned one stops costing money. Every reconnect extends
# it, so an active session never expires mid-turn.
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
    """False once the box is gone.

    A session's conversation outlives its files, and the caller has to be able to
    tell -- `open_turn` terminates with `sandbox_unavailable` rather than quietly
    starting an empty box under a history that assumes otherwise.
    """
    if not sandbox_id:
        return False
    try:
        return _Sandbox().connect(sandbox_id).is_running()
    except Exception:
        return False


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
