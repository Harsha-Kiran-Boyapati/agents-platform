"""A local working directory per session. The stand-in for E2B.

Its storage is a directory, so it is already durable across turns and across
process restarts -- `pause` has nothing to do. That makes it the *more*
persistent of the two backends in wall-clock terms, which is the opposite of
what the name suggests and worth knowing before trusting a local demo to prove
anything about lifetime.

`shell=True` on the host. Never behind a public URL.
"""
from __future__ import annotations

import os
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


# An allowlist, not a denylist: a denylist misses whatever secret is added to
# the environment next. HOME and TMPDIR are overridden to the sandbox, because
# the real HOME holds a shell profile with our provider keys in it.
INHERITED = ("PATH", "LANG", "LC_ALL", "TZ")
FALLBACK_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


def _env(cwd: pathlib.Path) -> dict:
    """The environment a tool command may see.

    Without this, `subprocess.run` inherits `os.environ` and any command the
    model runs can read `OPENROUTER_API_KEY` with `printenv`. That is not a
    deployment concern -- it is true running locally.

    **This is mitigation, not isolation.** It removes the trivial path; it does
    not stop a command reading a secret by absolute path from the host
    filesystem, because the process still runs on the host. Only a real sandbox
    fixes that, which is why this file exists to be replaced.
    """
    env = {k: os.environ[k] for k in INHERITED if k in os.environ}
    env.setdefault("PATH", FALLBACK_PATH)
    env["HOME"] = str(cwd)
    env["TMPDIR"] = str(cwd)
    return env


def execute(sandbox_id: str, command: str, timeout: float = 30.0) -> tuple[str, bool]:
    cwd = ensure(sandbox_id)
    try:
        r = subprocess.run(command, shell=True, cwd=cwd, capture_output=True,
                           text=True, timeout=timeout, env=_env(cwd))
    except subprocess.TimeoutExpired:
        return (f"timed out after {timeout}s", True)
    out = (r.stdout + r.stderr).strip()
    return (out or f"(exit {r.returncode}, no output)", r.returncode != 0)


def pause(sandbox_id: str) -> None:
    """Nothing to do: a directory is already a durable snapshot."""


def destroy(sandbox_id: str) -> None:
    shutil.rmtree(ROOT / sandbox_id, ignore_errors=True)
