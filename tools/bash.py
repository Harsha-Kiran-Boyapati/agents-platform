"""bash: run a command in the session's sandbox.

Returns text and is_error, matching agent.tool_result -- no exit_code and no
duration, because the reference's tool result carries neither.
"""
from __future__ import annotations

from harness.tools import ToolResult
import sandbox


class Bash:
    NAME = "bash"
    DESCRIPTION = "Run a shell command in the session's working directory."
    SCHEMA = {"type": "object",
              "properties": {"command": {"type": "string", "description": "the command"}},
              "required": ["command"]}

    def __init__(self, sandbox_id: str):
        self.sandbox_id = sandbox_id

    def run(self, command: str) -> ToolResult:
        text, err = sandbox.backend().execute(self.sandbox_id, command)
        return ToolResult(text, is_error=err)
