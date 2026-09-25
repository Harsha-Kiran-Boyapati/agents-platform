# Tasks

Derived from `ACCEPTANCE.md`, not invented. A task earns a place here only by
closing an acceptance step or holding an invariant that one depends on.

Five fields, always. **Done when** names a test, not a feeling — a task without
one is how "the gate" stayed *next* for three days.

**Blocking edges**, which the first draft of this file was missing:

```
T10 (concurrent appends)  ──blocks──▶  T8 (the gate, threads in a session)
T1  (cap tool output)     ──blocks──▶  T5 (unfixable overflow)
T2  (budget ceiling)      ──blocks──▶  acceptance step 8
T3, T4, T7, T9, T11       ── no blockers, can start now
```

T10 → T8 is the one that matters: multiagent means concurrent writers in one
session, so building the gate on an append path that drops 0.5% of events
would bake the defect in.

Owner is a worktree: `be` = `agents-platform` (backend), `fe` =
`agents-platform-fe`. One database, in `be`.

---

## T1 — Cap tool output before it is appended

- **why** — settles *capping* in `hk-decisions.md`. Once an oversized result is
  in the log, every reader pays for it forever and clearing it later cannot
  undo that; truncating at projection time is too late.
- **done when** — `test_a_huge_tool_result_is_truncated_before_the_append`:
  a 1 MB stdout produces an event under 64 KiB carrying
  `truncated: true` and `original_bytes`, head and tail both present.
- **touches** — `harness/activities.py` (the run-tool activity), `tools/bash.py`
- **owner** — be

## T2 — A session budget ceiling, in USD

- **why** — acceptance step 8. `harness/activities.py:158` already reads
  `s.get("budget")` and the column does not exist, so the feature is inert and
  has been since it was written.
- **done when** — `test_a_session_stops_at_its_budget_and_closes_open_calls`:
  a session with a ceiling below its next request stops, emits a terminal-but-
  resumable status, and leaves no unanswered `agent.tool_use`.
- **touches** — `store/schema.sql` (`budget_usd NUMERIC`), `store/sessions.py`,
  `api/sessions.py`, `harness/workflows.py`, `projections/cost.py`
- **owner** — be

## T3 — Reconcile our cost sum against the provider

- **why** — acceptance step 7. `generation_id` is recorded
  (`harness/client.py:214`) and nothing reads it, so "our sum is right" is
  currently an assertion about our own arithmetic.
- **done when** — `test_every_charge_carries_a_generation_id` (stubbed) and a
  `@pytest.mark.live` check that each id resolves against OpenRouter and the
  costs agree to the cent.
- **touches** — `projections/cost.py`, `tests/`, `scripts/acceptance.py`
- **owner** — be

## T4 — Prove the total order under real concurrency

- **why** — the no-`seq` decision rests on `processed_at` being a total order,
  and `UNIQUE (session_id, processed_at)` means a collision is an *exception*,
  not a silent reorder. `test_processed_at_is_strictly_increasing` is a
  sequential loop and proves nothing about it.
- **done when** — `test_concurrent_appends_never_collide`: 8 threads × 20
  appends produce 160 distinct, ordered rows with no unique violation.
- **touches** — `tests/`
- **owner** — be

## T5 — An input compaction cannot fix must fail loudly

- **why** — settles part of *capping*. The overflow path calls `reduce` and
  retries; when the system prompt alone exceeds the window there is nothing to
  fold, so the loop must stop rather than compact-retry forever. This is the
  one gap that can burn money in a tight loop.
- **done when** — `test_an_unfixable_overflow_terminates_instead_of_looping`:
  `reduce` returning `nothing_to_do` on an overflow yields one terminal
  `session.error` naming the size, and exactly one model attempt after it.
- **touches** — `harness/step.py`, `harness/activities.py`
- **owner** — be

## T6 — Kill the worker mid-tool-call and finish anyway

- **why** — acceptance step 5, the whole case for event sourcing. Temporal plus
  the idempotency keys should make this hold; nothing proves it end to end.
- **done when** — `test_a_killed_worker_resumes_and_runs_the_command_once`:
  a tool that writes a marker file then dies, replayed, leaves exactly one
  marker and a closed `tool_result`.
- **touches** — `tests/`, possibly `harness/activities.py`
- **owner** — be

## T7 — `Idempotency-Key` on POST

- **why** — a retried `POST /v1/sessions/{id}/events` currently creates two
  `user.message` rows. Idempotency exists at the activity layer and stops at
  the API edge, which is where retries actually come from.
- **done when** — `test_a_replayed_send_creates_one_event`: the same key twice
  returns the same event id and appends once.
- **touches** — `store/schema.sql`, `store/events.py`, `api/events.py`
- **owner** — be

## T8 — The gate

- **why** — P4, and the one feature the `step()`-not-`run()` contract was
  designed for. It is the real test of whether the architecture works, and it
  is the largest thing between here and a product.
- **done when** — a permission policy of `always_ask` produces
  `session.status_idle` with `stop_reason.requires_action.event_ids`, and a
  `user.tool_confirmation` answering one id re-emits idle with the remainder.
- **touches** — `store/agents.py`, `harness/step.py`, `harness/activities.py`,
  `api/events.py`, `projections/`
- **owner** — be

## T10 — Concurrent appends must not drop events

- **why** — found by T4 on 2026-09-25, and it is the most serious open bug.
  `_NEXT` reads `max(processed_at)` inline; under `autocommit=True` two
  concurrent appends read the same max, compute the same `+1µs`, and
  `UNIQUE (session_id, processed_at)` rejects the loser. `append()` raises and
  the event is lost. Measured: **~0.5% loss at 16 threads x 50 appends**, in
  five trials out of five. Ordering was correct in every trial -- it is
  availability that fails, not the order.
- **the decision to make** — (a) bounded retry on `UniqueViolation`, which
  keeps the design as-is but can cascade under heavy contention;
  (b) `pg_advisory_xact_lock(hashtext(session_id))` so appends to one session
  serialise, deterministic but needs an explicit transaction since the pool is
  autocommit; (c) reintroduce a per-session sequence, which is the `seq` column
  that was deliberately removed.
- **done when** — `test_concurrent_appends_never_collide` at 16 x 50, five
  consecutive runs, loses nothing and stays ordered.
- **touches** — `store/events.py`, `store/db.py` if (b)
- **owner** — be

## T11 — Rename `ThreadTurn`, or decide `turn` is the word

- **why** — `CONTEXT.md` resolves a live conflict: `period` (8 sites) and
  `turn` (13 sites) name the same thing, while `docs/API.md:265` asserts
  "there is no turn". The glossary's reading is that these are two concepts
  sharing one English word — a **period** is an activation, a **turn** is the
  user/assistant pairing that does not exist and has no id. Under that reading
  `class ThreadTurn` is misnamed.
- **the catch** — this is not a free rename. `@workflow.defn` registers the
  class name as the workflow *type* with the Temporal server, and
  `harness/workflows.py:98` already keeps an old class around because
  `ApplicationError.type` carries it. So it is a wide refactor with a
  workflow-versioning implication, sequenced expand-contract, not a sed.
- **done when** — either the rename lands with in-flight workflows still
  resolvable, or `CONTEXT.md` is amended to make `turn` the canonical word and
  `docs/API.md:265` is reworded to say what it actually means.
- **touches** — `harness/workflows.py`, `harness/worker.py`, `CONTEXT.md`,
  `docs/API.md`
- **owner** — be

## T9 — Consolidate the docs, 12 files to 7

- **why** — settled 2026-09-25. 3168 lines of docs against 2714 of Python, and
  `SPEC.md` described a lease that had been deleted. One normative doc, the
  rest dated journals.
- **done when** — `SPEC.md` merged into `API.md` and gone; `CONSOLE-PARITY.md`
  folded into `UI.md`; `FINDINGS.md` + `VERIFICATION.md` merged; `NEXT.md`
  deleted; `README.md` carries a *read this when* table.
- **touches** — `docs/`, `README.md`
- **owner** — be

---

## Deferred decisions

Open in `hk-decisions.md`, blocking nothing in `ACCEPTANCE.md`. Listed so they
are visible without being pending work. Deferred 2026-09-25.

- what happens to files and artifacts generated in a session
- what happens to a sandbox's filesystem after the session ends
- is the LLM router a separate component
- what happens when the chosen model is down
- what is logged, as distinct from what is evented
- how retries are stored (partly answered by `session.status_rescheduled`)

**Settled 2026-09-25:** timeouts (model 90s × 3 attempts; tool 30s; no
wall-clock turn limit — bounded by `MAX_STEPS` and budget; stuck is Temporal's
heartbeat timeout), capping (T1, T5), and billing on a failed call (charge what
the provider charged; absorption is an invoice-time decision, not a log-time
one).
