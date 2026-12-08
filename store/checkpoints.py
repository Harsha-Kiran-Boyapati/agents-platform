"""Checkpoints: a session's saved files, one version per turn that changed them."""
from __future__ import annotations

from . import db, ids

_META = "id, session_id, seq, label, size, created_at"


def latest(session_id: str) -> dict | None:
    return db.one("SELECT id, seq, digest FROM checkpoints WHERE session_id = %s "
                  "ORDER BY seq DESC LIMIT 1", session_id)


def add(session_id: str, *, label: str | None, digest: str, data: bytes) -> dict | None:
    """Store a version, or None if the newest one already has these files."""
    last = latest(session_id)
    if last and last["digest"] == digest:
        return None
    seq = (last["seq"] if last else 0) + 1
    return db.one(f"""INSERT INTO checkpoints (id, session_id, seq, label, digest, size, data)
                      VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING {_META}""",
                  ids.checkpoint(), session_id, seq, (label or "")[:200] or None, digest,
                  len(data), data)


def list_for(session_id: str) -> list[dict]:
    return db.q(f"SELECT {_META} FROM checkpoints WHERE session_id = %s ORDER BY seq DESC",
                session_id)


def get(session_id: str, seq: int) -> dict | None:
    return db.one(f"SELECT {_META}, data FROM checkpoints WHERE session_id = %s AND seq = %s",
                  session_id, seq)
