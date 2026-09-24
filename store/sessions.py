"""Sessions: the run. Owns its sandbox, and the lease that makes a crashed
worker detectable."""
from __future__ import annotations

import json

from sandbox import local

from . import agents, cursor, db, ids

LEASE_SECONDS = 30


def create(*, agent_id: str, version: int | None = None, overrides: dict | None = None,
           title: str | None = None) -> dict:
    snap = agents.resolve(agent_id, version, overrides)
    sid = ids.session()
    db.one("""INSERT INTO sessions (id, title, agent_id, agent_version, agent_overrides,
                                    agent_snapshot, sandbox_id, status)
              VALUES (%s, %s, %s, %s, %s, %s, %s, 'idle') RETURNING id""",
           sid, title, agent_id, snap["version"],
           json.dumps(overrides) if overrides else None, json.dumps(snap),
           local.provision(sid))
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


def thread(thread_id: str) -> dict | None:
    return db.one("SELECT * FROM session_threads WHERE id = %s", thread_id)


def set_thread_status(thread_id: str, status: str) -> None:
    db.one("""UPDATE session_threads SET status = %s, updated_at = now()
              WHERE id = %s RETURNING id""", status, thread_id)


def begin_session(session_id: str) -> bool:
    """The first thread in claims the session bracket.

    A session is `running` while ANY thread is -- verified against a live
    multiagent session, where the coordinator went idle for two seconds while
    its child worked and no `session.status_idle` was emitted. Conditional, so
    two threads starting together cannot both emit the event.
    """
    return db.one("""UPDATE sessions SET status = 'running', updated_at = now()
                     WHERE id = %s AND status = 'idle' AND archived_at IS NULL
                     RETURNING id""", session_id) is not None


def end_session(session_id: str, thread_id: str) -> bool:
    """The last thread out closes the bracket. Same conditional trick: two
    threads idling in the same microsecond cannot both win."""
    return db.one("""UPDATE sessions SET status = 'idle', updated_at = now()
                     WHERE id = %s AND status = 'running'
                       AND NOT EXISTS (SELECT 1 FROM session_threads
                                       WHERE session_id = %s AND status = 'running'
                                         AND id <> %s)
                     RETURNING id""", session_id, session_id, thread_id) is not None


def list_all(agent_id: str | None = None, status: str | None = None,
             *, limit: int = 50, after: str | None = None, order: str = "desc",
             include_archived: bool = True) -> dict:
    """Embeds the agent's name: the list screen shows it, and an N+1 for one
    column is not worth it."""
    sql = ["""SELECT s.*, s.agent_snapshot->>'name' AS agent_name
              FROM sessions s WHERE TRUE"""]
    args = []
    if agent_id:
        sql.append("AND s.agent_id = %s"); args.append(agent_id)
    if status:
        sql.append("AND s.status = %s"); args.append(status)
    if not include_archived:
        sql.append("AND s.archived_at IS NULL")
    keyset, kargs = cursor.where(order, after, alias="s")
    sql.append(keyset); args += kargs
    sql.append(cursor.order_by(order, alias="s"))
    sql.append("LIMIT %s"); args.append(limit + 1)
    return cursor.page(db.q(" ".join(sql), *args), order=order, limit=limit)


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


def heartbeat(session_id: str, owner: str) -> bool:
    """Renew the lease. False means we no longer hold it -- the caller must stop
    writing, because someone else may already be driving this session."""
    return db.one(
        f"""UPDATE sessions SET lease_expires = now() + interval '{LEASE_SECONDS} seconds'
            WHERE id = %s AND lease_owner = %s RETURNING id""",
        session_id, owner) is not None


def release(session_id: str, status: str = "idle") -> None:
    db.one("""UPDATE sessions SET status = %s, lease_owner = NULL, lease_expires = NULL,
                                  updated_at = now()
              WHERE id = %s RETURNING id""", status, session_id)


def set_status(session_id: str, status: str) -> None:
    """Status without touching the lease. Temporal owns exclusivity now; this
    column is what the API and the list screen read."""
    db.one("UPDATE sessions SET status = %s, updated_at = now() WHERE id = %s RETURNING id",
           status, session_id)


def set_usage(session_id: str, usage: dict) -> dict:
    """Cumulative totals, recomputed from the log rather than incremented --
    the log is the source of truth, so this column is a cache of it."""
    return db.one("UPDATE sessions SET usage = %s WHERE id = %s RETURNING usage",
                  json.dumps(usage), session_id)


def set_title(session_id: str, title: str) -> None:
    db.one("UPDATE sessions SET title = %s, updated_at = now() WHERE id = %s RETURNING id",
           title, session_id)


def archive(session_id: str) -> dict | None:
    """Idle only. A running session is interrupted first -- there is no force
    flag, exactly as the reference refuses one."""
    return db.one("""UPDATE sessions SET archived_at = now(), updated_at = now()
                     WHERE id = %s AND status <> 'running' AND archived_at IS NULL
                     RETURNING *""", session_id)


def delete(session_id: str) -> bool:
    return db.one("""DELETE FROM sessions WHERE id = %s AND status <> 'running'
                     RETURNING id""", session_id) is not None


def abandoned(limit: int = 20) -> list[dict]:
    """Running sessions whose worker stopped heartbeating."""
    return db.q("""SELECT * FROM sessions WHERE status = 'running'
                   AND (lease_expires IS NULL OR lease_expires < now()) LIMIT %s""", limit)
