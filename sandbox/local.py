"""Directories on this machine: one per running instance, one per stored handle.

A snapshot is a copy of a directory, which is why this backend is the cheap one
to reason about -- the thing E2B does with a storage layer, it does with `cp -r`.

`shell=True` on the host. Never behind a public URL: see `e2b` for the backend
that exists because of that sentence.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import tempfile
import uuid

ROOT = pathlib.Path(tempfile.gettempdir()) / "platform-sandboxes"
LIVE = ROOT / "live"            # instances: deleted when a turn ends
STATE = ROOT / "state"          # handles: what a session actually owns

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


def start(handle: str | None) -> str:
    instance = uuid.uuid4().hex[:16]
    d = LIVE / instance
    d.parent.mkdir(parents=True, exist_ok=True)
    src = STATE / handle if handle else None
    if src and src.is_dir():
        shutil.copytree(src, d)
    else:
        d.mkdir(parents=True, exist_ok=True)
    return instance


def execute(instance: str, command: str, timeout: float = 30.0) -> tuple[str, bool]:
    # An empty id would resolve to LIVE itself -- the directory holding every
    # instance -- so a caller that forgot to start one would run commands in the
    # shared parent and see another turn's files.
    cwd = LIVE / instance if instance else None
    if cwd is None or not cwd.is_dir():
        return (f"sandbox error: instance {instance!r} is not running", True)
    try:
        r = subprocess.run(command, shell=True, cwd=cwd, capture_output=True,
                           text=True, timeout=timeout, env=_env(cwd))
    except subprocess.TimeoutExpired:
        return (f"timed out after {timeout}s", True)
    out = (r.stdout + r.stderr).strip()
    return (out or f"(exit {r.returncode}, no output)", r.returncode != 0)


def close(instance: str) -> str | None:
    src = LIVE / instance
    if not src.is_dir():
        return None
    handle = uuid.uuid4().hex[:16]
    STATE.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, STATE / handle)
    shutil.rmtree(src, ignore_errors=True)
    return handle


def discard(handle: str) -> None:
    if handle:
        shutil.rmtree(STATE / handle, ignore_errors=True)
