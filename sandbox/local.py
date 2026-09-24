"""A local working directory per session. P1's stand-in for E2B.

No volumes, deliberately: the directory dies with the session, exactly as a
plain sandbox does. Swapping in E2B replaces this file and nothing else.
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(tempfile.gettempdir()) / "platform-sandboxes"


MARKER = ".platform-sandbox"


def provision(sandbox_id: str) -> str:
    d = ROOT / sandbox_id
    d.mkdir(parents=True, exist_ok=True)
    (d / MARKER).write_text(sandbox_id)
    return sandbox_id


def alive(sandbox_id: str) -> bool:
    """A sandbox can die independently of the session -- an E2B idle timeout, or
    /tmp being swept. The marker distinguishes "our box" from an empty directory
    that mkdir would happily recreate, which is what made the failure silent."""
    return (ROOT / sandbox_id / MARKER).is_file()


def ensure(sandbox_id: str) -> pathlib.Path:
    d = ROOT / sandbox_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def execute(sandbox_id: str, command: str, timeout: float = 30.0) -> tuple[str, bool]:
    cwd = ensure(sandbox_id)
    try:
        r = subprocess.run(command, shell=True, cwd=cwd, capture_output=True,
                           text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return (f"timed out after {timeout}s", True)
    out = (r.stdout + r.stderr).strip()
    return (out or f"(exit {r.returncode}, no output)", r.returncode != 0)


def destroy(sandbox_id: str) -> None:
    shutil.rmtree(ROOT / sandbox_id, ignore_errors=True)
