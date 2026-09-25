"""Tools, and how a session's set of them is assembled.

This is the layer that knows about sandboxes. The harness does not: it decides
*that* a tool runs and never learns where. Keeping assembly here is what lets
`harness/` import `tools` without ever importing `sandbox`.
"""
from __future__ import annotations

from harness.tools import Registry, ToolRegistry, ToolResult  # noqa: F401

from .bash import Bash


def registry_for(instance: str) -> Registry:
    """The tools that run against one sandbox instance.

    An instance, not a session: the machine lives for a turn and the session
    owns only the filesystem state it leaves behind (ADR-0012).
    """
    return Registry([Bash(instance)])
