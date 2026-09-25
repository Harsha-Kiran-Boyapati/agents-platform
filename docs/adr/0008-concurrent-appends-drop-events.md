---
status: proposed
---

# Concurrent appends to one session drop events

Measured 2026-09-25: at 16 threads × 50 appends, roughly 0.5% of appends raise
`UniqueViolation` and the event is lost, in five trials out of five. The next
position is computed inline as `max(processed_at) + 1µs`; under
`autocommit=True` each insert is its own READ COMMITTED transaction, so two
concurrent appends read the same max, compute the same value, and
`UNIQUE (session_id, processed_at)` rejects the loser. Ordering was correct in
every trial — availability was not. Pinned by an xfail test.

It is barely reachable today because one workflow drives a thread, and squarely
reachable by design once threads run concurrently in a session, so this blocks
the gate and multiagent.

## Considered options

- **Bounded retry** on `UniqueViolation`. Keeps ADR-0002 exactly as it stands,
  about five lines. Can cascade under heavy contention, though two attempts
  would cover the observed rate.
- **`pg_advisory_xact_lock(hashtext(session_id))`**, so appends to one session
  serialise. Deterministic and correct at any contention, but needs an explicit
  transaction because the pool is autocommit, so it reaches into `store/db.py`.
- **A per-session sequence**, which is the `seq` column ADR-0002 removed.
  Correct and boring, at the cost of reversing a well-argued decision.

Undecided. Whoever decides should record which and why here.
