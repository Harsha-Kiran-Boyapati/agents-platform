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

from . import allowed_hosts

# The ceiling on one turn's work, not on a session. A session's files survive
# between turns as a snapshot, so this only has to outlast the longest turn.
TURN_TIMEOUT_SECONDS = int(os.environ.get("E2B_SANDBOX_TIMEOUT", "900"))
MARKER = "PLATFORM_SANDBOX"

# A timeout pauses the box instead of destroying it (#24). The API's default is
# to kill, which made a turn past the deadline a silent revert: `close()` could
# not snapshot a box that no longer existed, returned None, and the session kept
# the previous turn's files with no error anywhere. Paused, it resumes on the
# next `connect` with its files intact -- verified live. Filesystem only, since
# the state of a sandbox is its filesystem.
LIFECYCLE = {"on_timeout": {"action": "pause", "keep_memory": False}}


def _network() -> dict:
    """Outbound access, denied unless allow-listed (#25), from the same
    `PLATFORM_SANDBOX_HOSTS` that `local` enforces.

    The API refuses `allow_out` domains unless `deny_out` names all traffic; the
    allow-list then takes precedence. Verified live: an allow-listed `pypi.org`
    answers and `pip install` works, while `example.com` is unreachable.
    """
    hosts = allowed_hosts()
    if not hosts:
        return {"allow_internet_access": False}
    return {"network": {"allow_out": hosts, "deny_out": ["0.0.0.0/0"]}}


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
    opts = dict(timeout=TURN_TIMEOUT_SECONDS, metadata={MARKER: "1"},
                lifecycle=LIFECYCLE, **_network())
    if handle:
        try:
            return S.create(template=handle, **opts).sandbox_id
        except Exception:
            pass
    return S.create(**opts).sandbox_id


def execute(instance: str, command: str, timeout: float = 30.0) -> tuple[str, bool]:
    try:
        sb = _Sandbox().connect(instance)      # resumes it, if a timeout paused it
        try:
            # push the deadline out from now, so the timeout bounds idleness
            # rather than the length of a turn that is still working
            sb.set_timeout(TURN_TIMEOUT_SECONDS)
        except Exception:
            pass                                # the pause above is the backstop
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
