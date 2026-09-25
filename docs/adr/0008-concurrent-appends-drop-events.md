---
status: accepted
---

# Concurrent appends retry rather than drop

`_NEXT` reads `max(processed_at)` and the write lands after it, so under
`autocommit=True` two concurrent writers read the same max, compute the same
microsecond, and `UNIQUE (session_id, processed_at)` rejects the loser.
Nothing caught the exception, so a detected collision became a **lost event** —
measured 2026-09-25 at roughly one per 1600 appends, in every trial. In a log
that *is* the state, that is unrecoverable.

**Decided: retry the statement**, up to 8 attempts, in `store.events._positioned`.
It is cheap because the statement recomputes `max()` — by the time the loser
retries, the winner's row is committed, so it lands one microsecond behind.
Measured 1 retry in 4800 appends at 16 concurrent writers and 0 in 4800 at 64.
Exhausting all 8 raises `PositionContention` rather than returning, because
silently dropping the event is the thing this exists to prevent.

`mark_processed` gets the same treatment. It races `append` for a position, and
a send arriving while a worker emits is the ordinary case.

## Considered options

- **Scope uniqueness per thread** — two partial unique indexes,
  `(thread_id, processed_at)` and `(session_id, processed_at) WHERE thread_id IS
  NULL`. Tested on a probe database: it also takes loss to zero, because two
  threads' rows stop being duplicates. **Rejected** because it lets two threads
  share a position, and the total order per session is what `read_for_model`
  slices on and what cursor pagination keys on. Measured 1 tie per 4800 appends
  — small, but it would force a tiebreak into `to_transcript`, `to_trace` and
  the events cursor, and narrow ADR-0002's claim, to fix something a retry fixes
  for nothing. Still the right move if one session ever has enough threads that
  the session-wide `max()` becomes a contention point.
- **`pg_advisory_xact_lock(hashtext(session_id))`** — correct at any contention,
  but needs an explicit transaction where the pool is autocommit, so it reaches
  into `store/db.py` to serialise something that was not contending.
- **A per-session sequence**, the `seq` column ADR-0002 removed. Correct and
  boring, at the cost of reversing a well-argued decision to solve a problem
  that turned out to be five lines.
- **Bump the candidate by a microsecond in Python** rather than re-running the
  statement. Rejected: it reuses a stale `max()` and can collide again, where
  re-running re-reads and converges in one attempt.

## Why the constraint stays in the database

Its job is detection, and the application cannot detect this: `SELECT max(...)`
then `INSERT` *is* the race, and any application-side check is stale before the
write lands. Without the constraint a collision is not an error but two events
at the same position, which silently breaks every reader that assumes a total
order. The database detects; the application handles. The bug was that the
application did not handle.
