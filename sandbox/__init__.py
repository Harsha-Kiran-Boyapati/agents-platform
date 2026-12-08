"""The sandbox contract.

A sandbox is where a tool's side effects land. Nothing above `tools/` may
import this package: the layering is

    harness  ->  tools  ->  sandbox

and each arrow is a protocol, not an implementation.

**The state of a sandbox is its filesystem. That is all it is.**

So the machine is disposable and the filesystem is not, and the contract says
which is which in its types. A **handle** names filesystem state and outlives
any container. An **instance** is a running box, created from a handle and
thrown away when the turn ends. A session stores a handle, never an instance
(ADR-0011, ADR-0012).

Deliberately absent: volumes, file upload/download. Network policy is one
allow-list shared by every backend (`allowed_hosts`).
"""
from __future__ import annotations

from typing import Protocol


class Sandbox(Protocol):
    """Four operations. `local` implements it as a module, which is why the
    conformance check is a test over attribute names rather than a subclass."""

    def start(self, handle: str | None) -> str:
        """Begin an instance from stored filesystem state. Returns its id.

        `None` means no state yet -- the first turn of a session, or one whose
        handle has gone. Starting fresh is the right answer to both: the
        conversation is intact and only the files are missing, which is
        something to tell the agent, not to end a session over.
        """

    def execute(self, instance: str, command: str,
                timeout: float = 30.0) -> tuple[str, bool]:
        """Run a command. Returns (output, is_error) -- the shape
        `agent.tool_result` carries, with no exit code and no duration, because
        the reference's tool result carries neither.

        Never raises. An unreachable sandbox is an `is_error` result the agent
        can read and react to, exactly like a command that failed.
        """

    def close(self, instance: str) -> str | None:
        """Snapshot the filesystem, discard the machine, return the new handle.

        One operation because they are one decision: a turn is over, keep what
        it wrote and stop paying for where it wrote it. Returning `None` means
        the snapshot failed -- the caller keeps the previous handle rather than
        losing the session's files to a transient error.
        """

    def discard(self, handle: str) -> None:
        """Forget stored filesystem state. Idempotent.

        Called when a session is deleted, and on the previous handle each time a
        new one replaces it -- a snapshot per turn retained forever is a storage
        leak with extra steps.
        """


REQUIRED = ("start", "execute", "close", "discard")

# The `session` lifecycle (ADR-0015): an agent that serves what it built keeps
# its instance between turns instead of closing it. These are the extra verbs
# that lifecycle needs; `turn` agents never call them.
#
#   start(handle, keep=True) -> instance   a box that pauses when idle and wakes
#                                          on a request to its URL
#   start(handle, template=name)           any lifecycle: what a box with no
#                                          snapshot starts from (agent config)
#   keep(instance, idle_seconds) -> handle snapshot the files, leave the box up
#   resume(instance) -> bool               reconnect; False if it is gone
#   background(instance, command)          start a process that outlives the
#                                          call (a dev server); never waits
#   expose(instance, port) -> url          where that process answers
#   kill(instance)                         stop paying for the box
#
# The handle stays the durable state for both lifecycles: a kept instance is a
# cache of it, and losing one means starting fresh from the handle.
KEEPING = ("keep", "resume", "background", "expose", "kill")

ENV_VAR = "PLATFORM_SANDBOX"
DEFAULT = "local"
HOSTS_VAR = "PLATFORM_SANDBOX_HOSTS"


def allowed_hosts() -> list[str]:
    """The hosts a sandbox may reach, from `PLATFORM_SANDBOX_HOSTS`. Empty means
    no outbound network at all.

    One policy for every backend, read here so it cannot drift: before this,
    `local` denied by default and E2B allowed everything (#25), so an agent that
    could not exfiltrate on one backend could on the other.
    """
    import os
    return [h.strip() for h in (os.environ.get(HOSTS_VAR) or "").split(",") if h.strip()]


def backend():
    """The sandbox implementation in force, chosen by `PLATFORM_SANDBOX`.

    Defaults to `local` rather than to whichever credential happens to be in the
    environment: a test machine with an E2B key in its shell must not silently
    start billing and reaching the network. Opting in is explicit.

    A function rather than a module-level binding, so a test can set the variable
    and a caller can be wrong about it exactly once.
    """
    import os
    name = (os.environ.get(ENV_VAR) or DEFAULT).strip().lower()
    if name == "e2b":
        from . import e2b
        return e2b
    if name != DEFAULT:
        raise ValueError(f"{ENV_VAR}={name!r}: expected 'local' or 'e2b'")
    from . import local
    return local
