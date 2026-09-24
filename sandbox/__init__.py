"""The sandbox contract.

A sandbox is where a tool's side effects land. Nothing above `tools/` may
import this package: the layering is

    harness  ->  tools  ->  sandbox

and each arrow is a protocol, not an implementation. Swapping `local` for a
real provider is one file.

Deliberately absent: volumes, file upload/download, network policy. A sandbox
dies with its session, which is the price of the no-volumes decision and is
stated in docs/RUNTIME.md rather than discovered.
"""
from __future__ import annotations

from typing import Protocol


class Sandbox(Protocol):
    """Four operations. `local` implements it as a module, which is why the
    conformance check is a test over attribute names rather than a subclass."""

    def provision(self, sandbox_id: str) -> str:
        """Create the box. Returns its id. Idempotent."""

    def alive(self, sandbox_id: str) -> bool:
        """False once the box is gone -- an idle timeout, a swept /tmp. The
        session's conversation can outlive its files, and callers must be able
        to tell."""

    def execute(self, sandbox_id: str, command: str,
                timeout: float = 30.0) -> tuple[str, bool]:
        """Run a command. Returns (output, is_error) -- the shape
        `agent.tool_result` carries, with no exit code and no duration,
        because the reference's tool result carries neither."""

    def destroy(self, sandbox_id: str) -> None:
        """Remove the box and everything in it."""


REQUIRED = ("provision", "alive", "execute", "destroy")
