"""Sessions: the run. Owns its sandbox, and the lease that makes a crashed
worker detectable."""
from __future__ import annotations

import json

from . import agents, db, ids

LEASE_SECONDS = 30


def create(*, agent_id: str, version: int | None = None, overrides: dict | None = None,
           title: str | None = None) -> dict:
    snap = agents.resolve(agent_id, version, overrides)
    sid = ids.session()
    db.one("""INSERT INTO sessions (id, title, agent_id, agent_version, agent_overrides,
                                    agent_snapshot, status)
              VALUES (%s, %s, %s, %s, %s, %s, 'idle') RETURNING id""",
           sid, title, agent_id, snap["version"],
           json.dumps(overrides) if overrides else None, json.dumps(snap))
    db.one("""INSERT INTO session_threads (id, session_id, parent_thread_id, agent_name,
                                           agent_snapshot, status)
              VALUES (%s, %s, NULL, %s, %s, 'idle') RETURNING id""",
           ids.thread(), sid, snap["name"], json.dumps(snap))
    return get(sid)


def get(session_id: str) -> dict | None:
    return db.one("SELECT * FROM sessions WHERE id = %s", session_id)


def primary_thread(session_id: str) -> dict:
    return db.one("""SELECT * FROM session_threads
                     WHERE session_id = %s AND parent_thread_id IS NULL""", session_id)


def threads(session_id: str) -> list[dict]:
    return db.q("SELECT * FROM session_threads WHERE session_id = %s ORDER BY created_at",
                session_id)


def list_all(agent_id: str | None = None, status: str | None = None,
             limit: int = 50) -> list[dict]:
    """Embeds the agent's name: the list screen shows it, and an N+1 for one
    column is not worth it."""
    sql = ["""SELECT s.*, s.agent_snapshot->>'name' AS agent_name
              FROM sessions s WHERE TRUE"""]
    args = []
    if agent_id:
        sql.append("AND s.agent_id = %s"); args.append(agent_id)
    if status:
        sql.append("AND s.status = %s"); args.append(status)
    sql.append("ORDER BY s.created_at DESC LIMIT %s"); args.append(limit)
    return db.q(" ".join(sql), *args)


def claim(session_id: str, owner: str) -> bool:
    """One conditional UPDATE, so claiming is atomic without a lock. No row
    returned means somebody else owns it."""
    return db.one(
        f"""UPDATE sessions
            SET lease_owner = %s, lease_expires = now() + interval '{LEASE_SECONDS} seconds',
                status = 'running', updated_at = now()
            WHERE id = %s AND status = 'idle' AND archived_at IS NULL
              AND (lease_expires IS NULL OR lease_expires < now())
            RETURNING id""", owner, session_id) is not None


def heartbeat(session_id: str, owner: str) -> None:
    db.one(f"""UPDATE sessions SET lease_expires = now() + interval '{LEASE_SECONDS} seconds'
               WHERE id = %s AND lease_owner = %s RETURNING id""", session_id, owner)


def release(session_id: str, status: str = "idle") -> None:
    db.one("""UPDATE sessions SET status = %s, lease_owner = NULL, lease_expires = NULL,
                                  updated_at = now()
              WHERE id = %s RETURNING id""", status, session_id)


def add_usage(session_id: str, input_tokens: int, output_tokens: int) -> dict:
    return db.one(
        """UPDATE sessions SET usage = jsonb_build_object(
               'input_tokens',  COALESCE((usage->>'input_tokens')::int, 0) + %s,
               'output_tokens', COALESCE((usage->>'output_tokens')::int, 0) + %s)
           WHERE id = %s RETURNING usage""", input_tokens, output_tokens, session_id)


def set_title(session_id: str, title: str) -> None:
    db.one("UPDATE sessions SET title = %s, updated_at = now() WHERE id = %s RETURNING id",
           title, session_id)


def abandoned(limit: int = 20) -> list[dict]:
    """Running sessions whose worker stopped heartbeating."""
    return db.q("""SELECT * FROM sessions WHERE status = 'running'
                   AND (lease_expires IS NULL OR lease_expires < now()) LIMIT %s""", limit)
