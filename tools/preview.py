"""restart_preview: (re)start the process that serves what the agent built.

Only offered to `session`-lifecycle agents with a `start` command (ADR-0015).
It exists because `bash` cannot do this: a process backgrounded with `&`,
`nohup` or `setsid` inside a command keeps the E2B call open until it times
out. The platform starts the server through the backend's `background` verb
instead, then checks the port answers.
"""
from __future__ import annotations

import time

from harness.tools import ToolResult
import sandbox

# how long to wait for the port to answer before reporting what the log says
READY_SECONDS = 20


class RestartPreview:
    NAME = "restart_preview"
    DESCRIPTION = ("Restart the dev server that serves the app in the preview panel, "
                   "then report whether it answers. Use after installing packages or "
                   "changing config. Never start a server with bash: it hangs.")
    SCHEMA = {"type": "object", "properties": {}, "required": []}

    def __init__(self, instance: str, cfg: dict):
        self.instance, self.cfg = instance, cfg

    def run(self) -> ToolResult:
        b = sandbox.backend()
        port = int(self.cfg.get("port") or 3000)
        start = self.cfg.get("start") or ""
        # Stop whatever holds the port, found by port rather than by name: a
        # `pkill -f <command>` would match the shell running it. `ss` because the
        # E2B image has it and has neither `fuser` nor `lsof`.
        b.execute(self.instance,
                  f"for p in $(ss -ltnpH 'sport = :{port}' 2>/dev/null "
                  f"| grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u); do kill $p; done; "
                  f"sleep 1; true")
        text, err = b.background(self.instance, start)
        if err:
            return ToolResult(text, is_error=True)
        probe = f"curl -s -o /dev/null -w '%{{http_code}}' http://localhost:{port}/"
        code = ""
        deadline = time.time() + READY_SECONDS
        while time.time() < deadline:
            code, _ = b.execute(self.instance, probe, timeout=10)
            if code.strip().isdigit() and code.strip() != "000":
                return ToolResult(f"dev server answers on port {port} (HTTP {code.strip()})")
            time.sleep(1.5)
        log, _ = b.execute(self.instance, "tail -n 30 preview.log 2>/dev/null || true")
        return ToolResult(f"dev server is not answering on port {port} after "
                          f"{READY_SECONDS}s. Last lines of preview.log:\n{log}",
                          is_error=True)
