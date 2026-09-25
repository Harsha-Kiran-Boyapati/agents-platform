"""The sandbox contract.

A sandbox is where a tool's side effects land. Nothing above `tools/` may
import this package: the layering is

    harness  ->  tools  ->  sandbox

and each arrow is a protocol, not an implementation. Swapping `local` for a
real provider is one file.

Deliberately absent: volumes, file upload/download, network policy.

**The state of a sandbox is its filesystem. That is all it is.**

Not an entity with a lifecycle you can observe, and not something a consumer can
name: `sandbox_id` is a storage key and stays off the wire (ADR-0011). A session
either still has its files or it does not. The five methods below are how *we*
manage that state, not a resource we expose.

It follows that the filesystem outlives idle periods and memory does not
(ADR-0010) -- `pause` at the end of a turn, and the next `execute` resumes from
the snapshot. Processes are not state worth keeping, because they are not the
filesystem.

A sandbox belongs to one session and is never shared (ADR-0005).
"""
from __future__ import annotations

from typing import Protocol


class Sandbox(Protocol):
    """Five operations. `local` implements it as a module, which is why the
    conformance check is a test over attribute names rather than a subclass."""

    def provision(self, sandbox_id: str) -> str:
        """Create the box. Idempotent.

        Returns the id everything else takes, which **need not be the one passed
        in** -- E2B mints its own and the caller's id becomes metadata. The
        return value is what gets stored in `sessions.sandbox_id`.
        """

    def alive(self, sandbox_id: str) -> bool:
        """True while the box exists -- **running or paused**.

        Paused counts as alive: its filesystem is intact and the next `execute`
        resumes it. Treating `paused` as dead is what used to terminate a session
        that had merely idled (ADR-0010).

        Must not have side effects. Asking whether a sandbox is alive must not
        start it, or every caller pays for a resume in order to decide whether it
        needs one.
        """

    def execute(self, sandbox_id: str, command: str,
                timeout: float = 30.0) -> tuple[str, bool]:
        """Run a command, resuming the box first if it is paused.

        Returns (output, is_error) -- the shape `agent.tool_result` carries, with
        no exit code and no duration, because the reference's tool result carries
        neither.

        Never raises. A sandbox that cannot be reached is an `is_error` result
        the agent can read and react to, exactly like a command that failed.
        """

    def pause(self, sandbox_id: str) -> None:
        """Snapshot the filesystem and release the compute.

        Called when a turn ends. A session can idle for days and its files must
        come back, but nobody should pay to keep a machine warm in between --
        so the filesystem persists and memory does not. Processes are gone on
        resume; that is the honest thing to tell an agent about a gap in time,
        and it is what the reference does.

        Idempotent, and a no-op is a valid implementation for a backend whose
        storage is already durable.
        """

    def destroy(self, sandbox_id: str) -> None:
        """Remove the box and everything in it. Idempotent."""


REQUIRED = ("provision", "alive", "execute", "pause", "destroy")

ENV_VAR = "PLATFORM_SANDBOX"
DEFAULT = "local"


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
