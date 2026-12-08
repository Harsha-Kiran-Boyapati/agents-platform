"""Sessions: the run, and its threads.

Exclusivity is not this module's job: `workflow_id = thread_id` in Temporal
runs at most one turn per thread, so a crashed worker is the cluster's
problem rather than a column's. The conditional UPDATE here guards the
session's derived status -- one statement, so a status transition is atomic
without a lock.
"""
from __future__ import annotations

import json


from . import agents, cursor, db, ids



def create(*, agent_id: str, version: int | None = None, overrides: dict | None = None,
           title: str | None = None, budget: dict | None = None,
           owner: str = "admin") -> dict:
    snap = agents.resolve(agent_id, version, overrides)
    sid = ids.session()
    # No sandbox is provisioned here. A session that never runs a tool never
    # needs one, and one that does gets it at the moment of the first tool call
    # -- which also means creating a session costs nothing and cannot fail
    # because a sandbox provider is having a bad minute.
    db.one("""INSERT INTO sessions (id, title, agent_id, agent_version, agent_overrides,
                                    agent_snapshot, status, budget, owner)
              VALUES (%s, %s, %s, %s, %s, %s, 'idle', %s, %s) RETURNING id""",
           sid, title, agent_id, snap["version"],
           json.dumps(overrides) if overrides else None, json.dumps(snap),
           json.dumps(budget) if budget else None, owner)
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
             include_archived: bool = True, visible_to: str | None = None) -> dict:
    """Embeds the agent's name: the list screen shows it, and an N+1 for one
    column is not worth it."""
    sql = ["""SELECT s.*, s.agent_snapshot->>'name' AS agent_name
              FROM sessions s WHERE TRUE"""]
    args = []
    if visible_to:      # the person's own, and any session of a public agent
        sql.append("""AND (s.owner = %s OR EXISTS (SELECT 1 FROM agents a
                      WHERE a.id = s.agent_id AND a.visibility = 'public'))""")
        args.append(visible_to)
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





def set_status(session_id: str, status: str) -> None:
    """The session's derived status, which the API and the list screen read.
    Unconditional on purpose: the caller has already decided, and exclusivity
    belongs to Temporal (ADR-0003), not to this column."""
    db.one("UPDATE sessions SET status = %s, updated_at = now() WHERE id = %s RETURNING id",
           status, session_id)


def set_usage(session_id: str, usage: dict) -> dict:
    """Cumulative totals, recomputed from the log rather than incremented --
    the log is the source of truth, so this column is a cache of it."""
    return db.one("UPDATE sessions SET usage = %s WHERE id = %s RETURNING usage",
                  json.dumps(usage), session_id)


def set_snapshot(session_id: str, handle: str | None) -> str | None:
    """Point the session at new filesystem state, returning the handle it
    replaced so the caller can discard it. Keeping every turn's snapshot would
    be a storage leak with extra steps."""
    row = db.one("""UPDATE sessions SET fs_snapshot = %s, updated_at = now()
                    WHERE id = %s
                    RETURNING (SELECT fs_snapshot FROM sessions WHERE id = %s) AS prior""",
                 handle, session_id, session_id)
    return (row or {}).get("prior")


def set_instance(session_id: str, instance: str | None) -> None:
    """The box a `session`-lifecycle agent keeps between turns (ADR-0015). A
    cache of `fs_snapshot`: losing it loses nothing but a running process."""
    db.one("""UPDATE sessions SET sandbox_instance = %s, updated_at = now()
              WHERE id = %s RETURNING id""", instance, session_id)


def set_budget(session_id: str, budget: dict | None) -> dict | None:
    """Idle only, as the reference requires -- raising a ceiling mid-turn would
    change the answer to a question the running turn has already asked."""
    return db.one("""UPDATE sessions SET budget = %s, updated_at = now()
                     WHERE id = %s AND status <> 'running' RETURNING *""",
                  json.dumps(budget) if budget else None, session_id)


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
    """Delete the row and the filesystem state it owned.

    The handle is read before the delete and discarded after it, in that order:
    a crash between them orphans a snapshot, where the reverse would delete
    files still owned by a live row. Archiving deliberately does not do this --
    it is reversible, and destroying a filesystem in response to an undo-able
    action is not.
    """
    row = db.one("SELECT fs_snapshot, sandbox_instance, owner, status FROM sessions "
                 "WHERE id = %s", session_id)
    if row and row["status"] != "running":
        # before the delete, which takes the events the sum is read from with it:
        # a person must not be able to hand their spending back by deleting it
        from . import keys
        keys.fold_deleted(row["owner"], session_id)
    gone = db.one("""DELETE FROM sessions WHERE id = %s AND status <> 'running'
                     RETURNING id""", session_id) is not None
    if gone and row and row["sandbox_instance"]:
        # a kept box costs money until it is killed (ADR-0015, decision 8)
        import sandbox
        sandbox.backend().kill(row["sandbox_instance"])
    if gone and row and row["fs_snapshot"]:
        import sandbox
        sandbox.backend().discard(row["fs_snapshot"])
    return gone


