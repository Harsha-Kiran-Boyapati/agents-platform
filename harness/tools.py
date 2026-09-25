"""What the harness knows about tools: definitions, and a way to run one.

The harness decides *that* a tool runs. It never learns where.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


MAX_RESULT_BYTES = 64 * 1024

# More tail than head. A command's failure message and its exit context are at
# the end, and that is what the agent needs in order to act; the head is kept
# only so the result is recognisable.
HEAD_SHARE = 0.4


def cap(text: str) -> tuple[str, int | None]:
    """Bound a tool result. Returns (text, original_bytes) -- None when untouched.

    Bytes, not characters, because the log stores JSON and it is the encoded size
    that costs. Enforced here rather than in a projection because the log is
    permanent: once an oversized result is appended every reader pays for it
    forever, and clearing it later cannot undo that. See docs/adr/0006.
    """
    raw = text.encode("utf-8")
    if len(raw) <= MAX_RESULT_BYTES:
        return text, None

    # the marker counts against the budget, so the result is never over the limit
    marker = f"\n... [truncated {len(raw) - MAX_RESULT_BYTES} bytes] ...\n"
    budget = MAX_RESULT_BYTES - len(marker.encode("utf-8"))
    head = int(budget * HEAD_SHARE)
    # decode with errors="ignore": a slice on bytes can land inside a multi-byte
    # character, and a tool result must never fail to be recorded because of it
    kept = (raw[:head].decode("utf-8", "ignore")
            + marker
            + raw[len(raw) - (budget - head):].decode("utf-8", "ignore"))
    return kept, len(raw)


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False


class ToolRegistry(Protocol):
    def definitions(self) -> list[dict]: ...
    def run(self, name: str, input: dict) -> ToolResult: ...


class Registry:
    def __init__(self, tools: list):
        self._by_name = {t.NAME: t for t in tools}
        self._tools = tools

    def definitions(self) -> list[dict]:
        return [{"name": t.NAME, "description": t.DESCRIPTION, "input_schema": t.SCHEMA}
                for t in self._tools]

    def run(self, name: str, input: dict) -> ToolResult:
        tool = self._by_name.get(name)
        if tool is None:
            return ToolResult(f"no such tool: {name}", is_error=True)
        try:
            return tool.run(**input)
        except TypeError as e:
            return ToolResult(f"bad arguments for {name}: {e}", is_error=True)
