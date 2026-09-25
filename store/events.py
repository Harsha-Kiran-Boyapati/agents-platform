"""The event log. Append-only, and the source of truth.

`processed_at` is the order, clamped strictly increasing per session -- the
same trick the reference uses (consecutive microsecond bumps for events
emitted together). NULL means the event never happened: queued, or orphaned
because the session terminated first.
"""
from __future__ import annotations

import json
from typing import Any

import psycopg

from . import cursor, db, ids

# monotonic per session: never equal to, never behind, the previous row
_NEXT = """COALESCE(
    (SELECT max(processed_at) FROM events WHERE session_id = %s) + interval '1 microsecond',
    now())"""

MAX_POSITION_ATTEMPTS = 8


def _positioned(sql: str, *args) -> dict:
    """Run a statement that computes its own `processed_at`, retrying on collision.

    `_NEXT` reads `max(processed_at)` and the write lands after it, so under
    `autocommit=True` two concurrent writers read the same max, compute the same
    microsecond, and `UNIQUE (session_id, processed_at)` rejects the loser.
    Measured at roughly one loss per 1600 appends before this existed -- and a
    lost event in a log that *is* the state is unrecoverable.

    The retry is the whole fix, and it is cheap because the statement recomputes
    `max()`: by the time the loser tries again the winner's row is committed, so
    it lands one microsecond behind it. Measured 1 retry in 4800 appends at 16
    writers and 0 in 4800 at 64. Bumping a candidate in Python instead would
    reuse a stale value and could collide again.

    Retrying rather than widening the constraint is deliberate. Scoping
    uniqueness per thread also stops the loss, but it lets two threads share a
    position, and the total order per session is what `read_for_model` slices on
    and what cursor pagination keys on. See docs/adr/0008.
    """
    for attempt in range(1, MAX_POSITION_ATTEMPTS + 1):
        try:
            return db.one(sql, *args)
        except psycopg.errors.UniqueViolation:
            if attempt == MAX_POSITION_ATTEMPTS:
                # Not a lost event: the caller still gets to decide. Silently
                # dropping it is what this function exists to prevent.
                raise PositionContention(
                    f"could not place an event after {attempt} attempts") from None


class PositionContention(RuntimeError):
    """Every attempt to place an event collided.

    Unreachable at any contention we have measured. If it ever fires, something
    is writing to one thread from two places at once -- exclusivity is
    `workflow_id = thread_id`, so that is a broken invariant, not load.
    """


def append(session_id: str, type: str, *, thread_id: str | None = None, **payload) -> dict:
    """Emit an event. Durable before it is streamed."""
    return _positioned(
        f"""INSERT INTO events (id, session_id, thread_id, type, payload, processed_at)
            VALUES (%s, %s, %s, %s, %s, GREATEST(now(), {_NEXT}))
            RETURNING *""",
        ids.event(), session_id, thread_id, type, json.dumps(payload), session_id)


def queue(session_id: str, type: str, *, request_key: str | None = None,
          **payload) -> dict:
    """Accept an inbound event. processed_at stays NULL until a worker applies it.

    `request_key` makes the send replayable. A retried POST -- which is what a
    client does on a timeout it cannot distinguish from a failure -- must not
    queue a second copy of the user's message. On a repeat the already-queued
    row is returned, so the caller sees the same event id it saw the first time.
    """
    if request_key is not None:
        prior = db.one("""SELECT * FROM events
                          WHERE session_id = %s AND request_key = %s""",
                       session_id, request_key)
        if prior:
            return prior
    try:
        return db.one(
            """INSERT INTO events (id, session_id, thread_id, type, payload,
                                   processed_at, request_key)
               VALUES (%s, %s, NULL, %s, %s, NULL, %s) RETURNING *""",
            ids.event(), session_id, type, json.dumps(payload), request_key)
    except psycopg.errors.UniqueViolation:
        # two concurrent retries of the same send: the loser reads the winner's
        # row rather than failing. The check above is the fast path; this is the
        # one that is actually correct under a race.
        if request_key is None:
            raise
        return db.one("""SELECT * FROM events
                         WHERE session_id = %s AND request_key = %s""",
                      session_id, request_key)


def mark_processed(event_id: str, session_id: str, thread_id: str | None = None) -> dict:
    """Give a queued event its position. Races `append` for it, so it retries
    too -- a send arriving while a worker emits is the ordinary case, not an
    exotic one."""
    return _positioned(
        f"""UPDATE events SET processed_at = GREATEST(now(), {_NEXT}), thread_id = %s
            WHERE id = %s RETURNING *""",
        session_id, thread_id, event_id)


def pending(session_id: str) -> list[dict]:
    """Inbound events not yet applied, oldest first."""
    return db.q("""SELECT * FROM events WHERE session_id = %s AND processed_at IS NULL
                   ORDER BY created_at""", session_id)


def read(session_id: str, *, thread_id: str | None = None, types: list[str] | None = None,
         processed_only: bool = False, order: str = "asc", limit: int | None = None,
         after=None) -> list[dict]:
    sql = ["SELECT * FROM events WHERE session_id = %s"]
    args: list[Any] = [session_id]
    if after is not None:
        sql.append("AND processed_at > %s"); args.append(after)
    if thread_id:
        sql.append("AND thread_id = %s"); args.append(thread_id)
    if types:
        sql.append("AND type = ANY(%s)"); args.append(types)
    if processed_only:
        sql.append("AND processed_at IS NOT NULL")
    # NULLs last in asc so unprocessed events sort after everything real
    sql.append(f"ORDER BY processed_at {'DESC NULLS FIRST' if order == 'desc' else 'ASC NULLS LAST'}")
    if limit:
        sql.append("LIMIT %s"); args.append(limit)
    return db.q(" ".join(sql), *args)


def page(session_id: str, *, types: list[str] | None = None, thread_id: str | None = None,
         limit: int = 100, after: str | None = None, order: str = "asc") -> dict:
    """The paginated read, for the API's list endpoint.

    Processed events only, and keyed on `processed_at`. Unprocessed rows are
    excluded on purpose: they have no position in the order, so there is no
    stable place to page through them, and by definition they have not happened.
    """
    keyset, kargs = cursor.where(order, after, col="processed_at")
    sql = [f"""SELECT * FROM events WHERE session_id = %s
               AND processed_at IS NOT NULL {keyset}"""]
    args: list[Any] = [session_id, *kargs]
    if thread_id:
        sql.append("AND thread_id = %s"); args.append(thread_id)
    if types:
        sql.append("AND type = ANY(%s)"); args.append(types)
    sql.append(cursor.order_by(order, col="processed_at"))
    sql.append("LIMIT %s"); args.append(limit + 1)
    return cursor.page(db.q(" ".join(sql), *args), order=order, limit=limit,
                       col="processed_at")


def unanswered_tool_uses(session_id: str) -> list[dict]:
    """agent.tool_use events with no matching agent.tool_result. A crash leaves
    these, and they make the message array invalid until closed."""
    return db.q(
        """SELECT * FROM events e WHERE e.session_id = %s AND e.type = 'agent.tool_use'
           AND NOT EXISTS (SELECT 1 FROM events r WHERE r.session_id = e.session_id
                           AND r.type = 'agent.tool_result'
                           AND r.payload->>'tool_use_id' = e.id)
           ORDER BY e.processed_at""", session_id)


def read_for_model(session_id: str) -> list[dict]:
    """The events the model path needs -- from the last compaction onward.

    Everything before `through_event_id` is folded into the summary anyway, so
    reading it only to discard it is waste that grows with the session. The
    compaction boundary is a read boundary as well as a projection one.

    Other readers (the trace, the transcript, the operator) still want the whole
    log, which is the point of keeping it.
    """
    mark = db.one("""SELECT payload FROM events
                     WHERE session_id = %s AND type = 'agent.thread_context_compacted'
                       AND processed_at IS NOT NULL
                     ORDER BY processed_at DESC LIMIT 1""", session_id)
    if not mark:
        return read(session_id)

    # The boundary is `through_event_id`, NOT the mark. The events between them
    # are the tail the fold replays verbatim, so starting at the mark would cut
    # off precisely the turns compaction meant to keep.
    through = db.one("""SELECT processed_at FROM events WHERE id = %s""",
                     (mark["payload"] or {}).get("through_event_id"))
    if not through or through["processed_at"] is None:
        return read(session_id)
    return db.q("""SELECT * FROM events WHERE session_id = %s
                   AND (processed_at >= %s OR processed_at IS NULL)
                   ORDER BY processed_at ASC NULLS LAST""",
                session_id, through["processed_at"])


def totals(session_id: str) -> dict:
    """Summed in SQL. Pulling every span row back to add two integers was a
    second full scan per turn."""
    r = db.one("""SELECT
            COALESCE(SUM((payload->'model_usage'->>'input_tokens')::int), 0)  AS input_tokens,
            COALESCE(SUM((payload->'model_usage'->>'output_tokens')::int), 0) AS output_tokens
          FROM events
          WHERE session_id = %s AND type = 'span.model_request_end'""", session_id)
    return {"input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"]}


def get(event_id: str) -> dict | None:
    return db.one("SELECT * FROM events WHERE id = %s", event_id)


def result_for(session_id: str, tool_use_id: str) -> dict | None:
    """The answer to one tool call, if it has one. This is what makes a tool
    activity safe to re-run: the side effect either already happened, in which
    case its result is here, or it did not."""
    return db.one("""SELECT * FROM events WHERE session_id = %s
                     AND type = 'agent.tool_result' AND payload->>'tool_use_id' = %s
                     ORDER BY processed_at LIMIT 1""", session_id, tool_use_id)


def model_request_by_key(session_id: str, key: str) -> dict | None:
    """A completed model request with this idempotency key.

    The span END carries the key and is written LAST, after the message and the
    tool_use events, so its presence means everything that request produced is
    in the log. A dangling START means we may have been billed for a request we
    never recorded -- which is worth knowing, and is why it is not written last.
    """
    return db.one("""SELECT * FROM events WHERE session_id = %s
                     AND type = 'span.model_request_end'
                     AND payload->>'idempotency_key' = %s
                     AND processed_at IS NOT NULL
                     ORDER BY processed_at DESC LIMIT 1""", session_id, key)
