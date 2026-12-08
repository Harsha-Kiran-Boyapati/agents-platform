"""Checkpoints: a session's saved files, one version per turn that changed them."""
from __future__ import annotations

from . import blobs, db, ids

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
    cid = ids.checkpoint()
    key = f"checkpoints/{session_id}/{seq}-{cid}.tar.gz" if blobs.enabled() else None
    if key:
        blobs.put(key, data)              # first: a row never points at nothing
    return db.one(f"""INSERT INTO checkpoints (id, session_id, seq, label, digest, size, data, blob_key)
                      VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {_META}""",
                  cid, session_id, seq, (label or "")[:200] or None, digest,
                  len(data), None if key else data, key)


def list_for(session_id: str) -> list[dict]:
    return db.q(f"SELECT {_META} FROM checkpoints WHERE session_id = %s ORDER BY seq DESC",
                session_id)


def get(session_id: str, seq: int) -> dict | None:
    row = db.one(f"SELECT {_META}, data, blob_key FROM checkpoints "
                 "WHERE session_id = %s AND seq = %s", session_id, seq)
    if row:
        key = row.pop("blob_key")
        if key:
            row["data"] = blobs.get(key)
    return row


def move_to_bucket() -> int:
    """Copy rows still holding their archive in Postgres into the bucket."""
    n = 0
    for r in db.q("SELECT id, session_id, seq, data FROM checkpoints WHERE data IS NOT NULL"):
        key = f"checkpoints/{r['session_id']}/{r['seq']}-{r['id']}.tar.gz"
        blobs.put(key, bytes(r["data"]))
        db.q("UPDATE checkpoints SET blob_key = %s, data = NULL WHERE id = %s", key, r["id"])
        n += 1
    return n
