"""What the harness knows about tools: definitions, and a way to run one.

The harness decides *that* a tool runs. It never learns where.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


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
