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

# The `session` lifecycle (ADR-0015): when the idle timeout expires the box
# pauses with its memory, so a dev server is still running when it wakes, and a
# request to its URL wakes it. Verified live 2026-12-08: same pid and in-memory
# state after both an explicit pause and an idle-timeout pause; the first
# request to a paused box was answered in under a second.
KEPT_LIFECYCLE = {"on_timeout": "pause", "auto_resume": True}
DEFAULT_IDLE_SECONDS = int(os.environ.get("E2B_SANDBOX_IDLE", "600"))
DOMAIN = os.environ.get("E2B_DOMAIN", "e2b.app")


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


def start(handle: str | None, keep: bool = False, template: str | None = None) -> str:
    """A fresh container, seeded from the session's snapshot when it has one.

    A handle that no longer resolves starts an empty box rather than raising.
    The conversation is intact and only the files are missing; that is something
    to tell the agent, not to end a session over.

    `keep` is the `session` lifecycle: the box pauses with its memory when idle
    and wakes on a request, instead of pausing filesystem-only as a backstop.

    `template` is what a box with no snapshot starts from (the agent's
    `sandbox.template`); `None` is E2B's default image.
    """
    S = _Sandbox()
    # request_timeout: a create that hangs on E2B's side (seen 2026-12-08, four
    # in a row) otherwise holds the activity until Temporal cancels it, and the
    # retry waits behind it. Failing in 30 s lets the activity's retry try again.
    opts = dict(timeout=TURN_TIMEOUT_SECONDS, metadata={MARKER: "1"}, request_timeout=30,
                lifecycle=KEPT_LIFECYCLE if keep else LIFECYCLE, **_network())
    if handle:
        try:
            return S.create(template=handle, **opts).sandbox_id
        except Exception:
            pass
    if template:
        opts["template"] = template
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


# ---- the `session` lifecycle (ADR-0015) ------------------------------------

def keep(instance: str, idle_seconds: int | None = None) -> str | None:
    """End a turn without ending the box: snapshot the files, then let it idle.

    The snapshot is still taken every turn, so losing the box never loses the
    files. The timeout is set explicitly because commands and URL requests do
    not reset it; after it expires the box pauses with its memory.
    """
    handle = None
    try:
        sb = _Sandbox().connect(instance)
        handle = sb.create_snapshot().snapshot_id
        sb.set_timeout(idle_seconds or DEFAULT_IDLE_SECONDS)
    except Exception:
        pass
    return handle


def resume(instance: str) -> bool:
    """Reconnect to a kept box, resuming it if it paused. False if it is gone,
    which the caller answers by starting fresh from the handle."""
    if not instance:
        return False
    try:
        _Sandbox().connect(instance, timeout=TURN_TIMEOUT_SECONDS)
        return True
    except Exception:
        return False


def background(instance: str, command: str) -> tuple[str, bool]:
    """Start a long-running process (a dev server) and return at once.

    Through the SDK's background mode, not the shell: a command backgrounded
    with `&`, `nohup` or `setsid` inside `commands.run` keeps the call open
    until its timeout -- found live while building this.
    """
    try:
        h = _Sandbox().connect(instance).commands.run(command, background=True)
        return (f"started (pid {h.pid})", False)
    except Exception as e:
        return (f"sandbox error: {type(e).__name__}: {e}"[:2000], True)


def expose(instance: str, port: int) -> str:
    """The URL a port answers on. Computed, not fetched: connecting would wake a
    paused box just to ask its address. The form `<port>-<id>.<domain>` was
    verified live against `get_host`."""
    return f"https://{port}-{instance}.{DOMAIN}"


def kill(instance: str) -> None:
    if not instance:
        return
    try:
        _Sandbox().kill(instance)
    except Exception:
        pass
