"""Tools, and how a session's set of them is assembled.

This is the layer that knows about sandboxes. The harness does not: it decides
*that* a tool runs and never learns where. Keeping assembly here is what lets
`harness/` import `tools` without ever importing `sandbox`.
"""
from __future__ import annotations

from harness.tools import Registry, ToolRegistry, ToolResult  # noqa: F401

from .bash import Bash
from .files import EditFile, WriteFile
from .preview import RestartPreview

# Tools an agent opts into by naming them in its `tools` list. `bash` is always
# there; these are not, so an agent that names none keeps exactly what it had.
OPTIONAL = {t.NAME: t for t in (WriteFile, EditFile)}


def _named(agent: dict | None) -> set[str]:
    out = set()
    for t in (agent or {}).get("tools") or []:
        name = t if isinstance(t, str) else (t or {}).get("name") if isinstance(t, dict) else None
        if name:
            out.add(name)
    return out


def registry_for(instance: str, agent: dict | None = None) -> Registry:
    """The tools that run against one sandbox instance.

    An instance, not a session: the machine lives for a turn and the session
    owns only the filesystem state it leaves behind (ADR-0012).

    `agent` is the session's frozen config. A `session`-lifecycle agent that
    serves something gets `restart_preview` too (ADR-0015); every other agent's
    tool list is exactly what it was.
    """
    tools = [Bash(instance)]
    named = _named(agent)
    tools += [cls(instance) for name, cls in OPTIONAL.items() if name in named]
    cfg = (agent or {}).get("sandbox") or {}
    if cfg.get("lifecycle") == "session" and cfg.get("start"):
        tools.append(RestartPreview(instance, cfg))
    return Registry(tools)
