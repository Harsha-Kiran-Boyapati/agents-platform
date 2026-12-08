"""Saving and restoring a session's files (checkpoints), through the sandbox's `execute`.

Nothing here needs a new sandbox verb: the archive travels as base64 over the same
command call every tool uses, so both backends work the same way. The agent's
`sandbox.save` says which directory and what to leave out:

    {"dir": "app", "exclude": ["node_modules", "dist"], "after": "<command to run after a restore>"}
"""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import shlex
import tarfile

import sandbox
from store import checkpoints, db

_logger = logging.getLogger(__name__)
CHUNK = 60_000      # base64 characters per command; one shell argument holds ~128 KB


def digest(data: bytes) -> str:
    """Of the files' names and contents, so two archives of the same files match
    whatever their timestamps and compression say."""
    h = hashlib.sha256()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        for m in sorted((m for m in t.getmembers() if m.isfile()), key=lambda m: m.name):
            h.update(m.name.encode() + b"\0" + hashlib.sha256(t.extractfile(m).read()).digest())
    return h.hexdigest()


def pack(instance: str, cfg: dict) -> bytes | None:
    """The saved directory as a .tar.gz, or None if it could not be read."""
    save = cfg.get("save") or {}
    ex = " ".join(f"--exclude={shlex.quote(e)}" for e in save.get("exclude") or [])
    out, err = sandbox.backend().execute(
        instance, f"tar czf - {ex} -C {shlex.quote(save['dir'])} . 2>/dev/null | base64 | tr -d '\\n'",
        timeout=60)
    if err:
        return None
    try:
        return base64.b64decode(out, validate=True)
    except Exception:
        return None


def save(session_id: str, instance: str, cfg: dict, label: str | None = None) -> dict | None:
    """Keep this turn's files as a new version if they changed. Never raises: a
    turn that did its work is not failed by a bookkeeping step."""
    if not (cfg.get("save") or {}).get("dir"):
        return None
    try:
        data = pack(instance, cfg)
        if not data:
            _logger.warning("checkpoint of session %s: could not read the files", session_id)
            return None
        if label is None:
            row = db.one("""SELECT payload FROM events WHERE session_id = %s AND type = 'user.message'
                            AND processed_at IS NOT NULL ORDER BY processed_at DESC LIMIT 1""", session_id)
            blocks = (row or {}).get("payload", {}).get("content") or []
            label = " ".join(b.get("text", "") for b in blocks if isinstance(b, dict)).strip()
        return checkpoints.add(session_id, label=label, digest=digest(data), data=data)
    except Exception:
        _logger.exception("checkpoint of session %s failed", session_id)
        return None


def unpack(instance: str, cfg: dict, data: bytes) -> str | None:
    """Make the saved directory exactly this version. None on success, else why not.

    Everything in the directory goes except what `exclude` names (packages and the
    like, which a version never held), then the archive is laid down, then `after`
    runs (installing packages, say)."""
    save = cfg["save"]
    b = sandbox.backend()
    tmp = ".checkpoint.b64"      # beside the project, not /tmp: the local sandbox denies /tmp
    text = base64.b64encode(data).decode()
    b.execute(instance, f"rm -f {tmp}")
    for i in range(0, len(text), CHUNK):
        out, err = b.execute(instance, f"printf %s {text[i:i + CHUNK]} >> {tmp}")
        if err:
            return out
    keep = " ".join(f"! -name {shlex.quote(e)}" for e in save.get("exclude") or [])
    d = shlex.quote(save["dir"])
    out, err = b.execute(
        instance,
        f"mkdir -p {d} && find {d} -mindepth 1 -maxdepth 1 {keep} -exec rm -rf {{}} + ; "
        f"base64 -d < {tmp} | tar xzf - -C {d} && rm -f {tmp}", timeout=60)
    if err:
        return out
    if save.get("after"):
        b.execute(instance, save["after"], timeout=180)
    return None
