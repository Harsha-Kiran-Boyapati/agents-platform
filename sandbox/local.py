"""Directories on this machine: one per running instance, one per stored handle.

A snapshot is a copy of a directory, which is why this backend is the cheap one
to reason about -- the thing E2B does with a storage layer, it does with `cp -r`.

Commands run under **Anthropic's Sandbox Runtime** (`srt`) when it is installed:
`sandbox-exec` on macOS, `bubblewrap` on Linux, with reads denied outside the
instance, writes denied outside the instance, and no network unless hosts are
listed. That is the difference between isolation and a scrubbed environment --
without it, `cat /Users/me/.bashrc` reads our provider keys, and no amount of
`env=` fixes that because the process is still on the host.

Without `srt` it falls back to a bare subprocess with a scrubbed environment,
which is mitigation and not isolation, and says so at the call site.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import uuid

from . import allowed_hosts

# NOT durable storage. /tmp is cleaned by the OS, so a `local` session's files
# do not survive a reboot while its event log does -- the log is in Postgres.
# That asymmetry is fine for a development backend and is the reason `e2b`
# exists; set PLATFORM_SANDBOX_ROOT if you want otherwise.
#
# Short on purpose. `srt` opens a Unix socket inside the instance directory, and
# a socket path over ~104 bytes fails with EINVAL -- which macOS's real temp
# root (/var/folders/<20 chars>/<12 chars>/T) blows through on its own. A
# sandbox root that cannot host a sandbox is a bad default.
ROOT = pathlib.Path(os.environ.get("PLATFORM_SANDBOX_ROOT")
                    or (tempfile.gettempdir() if os.name == "nt"
                        else "/tmp/agents-platform"))
LIVE = ROOT / "live"            # instances: deleted when a turn ends
STATE = ROOT / "state"          # handles: what a session actually owns
PROFILES = ROOT / "profiles"    # srt configs, OUTSIDE the instance it confines
RUN = ROOT / "run"              # per-instance scratch: srt's socket, and TMPDIR

# An allowlist, and empty by default -- `srt` refuses "*" outright, so there is
# no "unrestricted" to fall back on. This is the reference's `limited`
# networking with `allowed_hosts`, which its own docs recommend over the
# unrestricted default for anything real.
ALLOWED_HOSTS = allowed_hosts()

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

    On its own this is mitigation and not isolation -- it hides the variable and
    does nothing about `cat ~/.bashrc`, which holds the same key. `srt` is what
    closes that, and this remains as the second layer and as the fallback when
    `srt` is not installed.
    """
    env = {k: os.environ[k] for k in INHERITED if k in os.environ}
    env.setdefault("PATH", FALLBACK_PATH)
    env["HOME"] = str(cwd)
    # NOT the instance directory. `srt` opens its mux socket in TMPDIR, and
    # pointing that at the instance would leave a socket in the agent's working
    # directory -- visible to `ls`, and snapshotted into the session's state.
    # A temp directory that does not survive the turn is also just correct.
    env["TMPDIR"] = str(_run_dir(cwd.name))
    return env


def _run_dir(instance: str) -> pathlib.Path:
    d = RUN / instance
    d.mkdir(parents=True, exist_ok=True)
    return d


def _srt() -> str | None:
    """`srt` if it is installed, else None. Checked per call rather than cached:
    a fallback that silently outlives an install is how you end up believing you
    are sandboxed."""
    return shutil.which("srt")


def _profile(instance: str) -> pathlib.Path:
    """The sandbox rules for one instance, written **outside** the directory they
    confine -- writes are denied outside the instance, so an agent cannot edit
    the file that is containing it.

    Reads are deny-then-allow: everything is readable by default, so the home
    tree is denied wholesale and the instance re-allowed. Writes are allow-only,
    so listing the instance is the whole permission. Network is allow-only and
    the list is usually empty.
    """
    PROFILES.mkdir(parents=True, exist_ok=True)
    path = PROFILES / f"{instance}.json"
    cwd, run = str(LIVE / instance), str(_run_dir(instance))
    path.write_text(json.dumps({
        "filesystem": {
            # ~ and /Users both, because one is where the shell profile with our
            # provider keys lives and the other is how an agent would spell it
            "denyRead": [str(pathlib.Path.home()), "/Users", "/home", "/root"],
            "allowRead": [cwd, run],
            "allowWrite": [cwd, run],
            "denyWrite": [],
        },
        "network": {"allowedDomains": ALLOWED_HOSTS, "deniedDomains": []},
    }))
    return path


def start(handle: str | None, keep: bool = False, template: str | None = None) -> str:
    # `keep` changes nothing here: a directory is already as persistent as a
    # kept box, which is the asymmetry ADR-0010 warns about. `template` names
    # an E2B image and has no local meaning: a fresh box is an empty directory.
    instance = uuid.uuid4().hex[:16]
    d = LIVE / instance
    d.parent.mkdir(parents=True, exist_ok=True)
    src = STATE / handle if handle else None
    if src and src.is_dir():
        shutil.copytree(src, d, symlinks=True)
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
    srt = _srt()
    argv = [srt, "-s", str(_profile(instance)), "-c", command] if srt else command
    try:
        r = subprocess.run(argv, shell=srt is None, cwd=cwd, capture_output=True,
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
    # Links are copied as links, never followed. This copy runs in the worker,
    # outside `srt`, so following one would read a path the sandbox is denied
    # and hand its contents to the next turn: `ln -s ~/.bashrc x` in one turn,
    # `cat x` in the next. A dangling link would also make the copy raise.
    shutil.copytree(src, STATE / handle, symlinks=True)
    shutil.rmtree(src, ignore_errors=True)
    _forget_profile(instance)
    return handle


def discard(handle: str) -> None:
    if handle:
        shutil.rmtree(STATE / handle, ignore_errors=True)


def _forget_profile(instance: str) -> None:
    """The rules and the scratch die with the instance they belonged to."""
    (PROFILES / f"{instance}.json").unlink(missing_ok=True)
    shutil.rmtree(RUN / instance, ignore_errors=True)


# ---- the `session` lifecycle (ADR-0015) ------------------------------------
# A development stand-in, like the rest of this backend. A background process
# runs on the host under the same confinement as a command, and listens on a
# host port, so two local sessions asking for the same port collide.

def keep(instance: str, idle_seconds: int | None = None) -> str | None:
    """Copy the files to a new handle and leave the instance where it is."""
    src = LIVE / instance
    if not src.is_dir():
        return None
    handle = uuid.uuid4().hex[:16]
    STATE.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, STATE / handle, symlinks=True)   # links as links, see close()
    return handle


def resume(instance: str) -> bool:
    return bool(instance) and (LIVE / instance).is_dir()


def background(instance: str, command: str) -> tuple[str, bool]:
    cwd = LIVE / instance if instance else None
    if cwd is None or not cwd.is_dir():
        return (f"sandbox error: instance {instance!r} is not running", True)
    srt = _srt()
    argv = [srt, "-s", str(_profile(instance)), "-c", command] if srt else command
    p = subprocess.Popen(argv, shell=srt is None, cwd=cwd, env=_env(cwd),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    with open(_run_dir(instance) / "pids", "a") as f:
        f.write(f"{p.pid}\n")
    return (f"started (pid {p.pid})", False)


def expose(instance: str, port: int) -> str:
    return f"http://localhost:{port}"


def kill(instance: str) -> None:
    """Stop the instance's background processes, then remove it."""
    if not instance:
        return
    import signal
    pids = _run_dir(instance) / "pids"
    if pids.exists():
        for line in pids.read_text().split():
            try:
                os.killpg(int(line), signal.SIGTERM)
            except (ProcessLookupError, PermissionError, ValueError):
                pass
    shutil.rmtree(LIVE / instance, ignore_errors=True)
    _forget_profile(instance)
