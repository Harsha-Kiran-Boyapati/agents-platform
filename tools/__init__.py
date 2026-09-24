"""Tools, and how a session's set of them is assembled.

This is the layer that knows about sandboxes. The harness does not: it decides
*that* a tool runs and never learns where. Keeping assembly here is what lets
`harness/` import `tools` without ever importing `sandbox`.
"""
from __future__ import annotations

from harness.tools import Registry, ToolRegistry, ToolResult  # noqa: F401

from .bash import Bash


def registry_for(session: dict) -> Registry:
    """The tools a session runs with. One place, so adding a tool is one line
    and the harness signature never changes."""
    return Registry([Bash(session["sandbox_id"] or session["id"])])
