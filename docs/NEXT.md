# Where this is up to

Written 2026-09-24, before compacting. The durable record of what is done
and what is next — do not rely on a task list surviving.

## Done

- **P1** — agents, sessions, the event log, a hand-rolled loop over Muse
  Spark, `bash` in a per-session directory, the HTTP API, SSE.
- **Most of P3** — interrupt-then-redirect in one call, model retries with
  `session.status_rescheduled` / `exhausted` / `terminal`, the lease with
  a heartbeat, the sweeper, `sandbox_unavailable` termination.
- **The UI** — React + Vite + TypeScript in `ui/`, served from `ui/dist`.
- **Conformance** — 45 checks against the live reference
  (`VERIFICATION.md`), 41 tests offline.

## Next, in order

**P5 is done** (2026-09-24, second session): agent `update` with no-op
detection, `409` on a stale version, `GET /v1/agents/{id}/versions`,
`POST /v1/agents/{id}/archive`, and cursor pagination wired into all three
list endpoints. See the "Pagination, as built" section of `API.md` for the
envelope and the two named divergences. 78 tests.

Because two sessions are working this branch at once, the split that avoided
collisions was: **anything needing `step()` is the harness session's** (P4's
gate, P6's delegation); **`store/` and `api/` are this one's**.

1. **P4 — the gate.** `always_ask` policies, `requires_action` with its
   `event_ids` worklist, `user.tool_confirmation`. The UI needs an
   approve/deny affordance bound to those ids, and the worklist means
   answering one re-emits idle with the remainder.
2. ~~P5 — agent versions.~~ Done. **Overrides** are still partial:
   `resolve` applies them at session creation, but there is no endpoint to
   change `agent.tools` on a running session, which `API.md` says P2 owes.
3. **P6 — threads and multiagent.** `session_threads` rows, delegation,
   cross-posting. The inspector's threads tab already renders them.
4. **E2B** in place of `sandbox/local.py` — one file, by design.

## Two things that need a human decision

- **A second process is committing to the `06-platform` branch.** Commits
  appeared during this session that I did not make (compaction, context
  reclaiming, lease fencing), and my UI work was swept into commits whose
  messages describe other things. Decide who owns this branch before more
  work lands.
- **Uncommitted at the time of writing:** lease fencing in
  `runtime/worker.py` and a compaction read fix in `store/events.py`,
  neither mine.

## Things that will bite

- `processed_at: null` means *never happened*, not *pending* — every
  projection must filter it. A terminated session keeps one forever.
- There is no turn. Nothing may group by one.
- Radix tabs need real pointer events; `.click()` will not switch them.


## Console parity pass (this session)

Three rounds of *look at the console → name the difference → close it*, logged
in `docs/CONSOLE-PARITY.md` with the verdict for each difference, including the
ones deliberately not copied.

The shell is now the console's: a 48px icon rail instead of a top nav, tables
instead of card rows, status pills, search and filters, skeleton rows,
breadcrumbs, stat tiles, and an inspector whose tabs carry counts. The colour
tokens are not guessed -- they are read out of the console's own stylesheet.

Two things grew beyond the UI, because a menu item that does nothing is worse
than no menu item:

- `POST /v1/sessions/{id}/archive` and `DELETE /v1/sessions/{id}` now route to
  the `store.sessions` functions that existed and were unreachable.
- `to_transcript` carries a model request's usage onto the item it produced, so
  a message can show what it cost.

And one bug fell out of watching the network during the pass: the event stream
replayed the whole log on every reconnect, so an idle session refetched itself
forever. Fixed with `Last-Event-ID`. See the parity doc.

Still open, in order: per-thread transcript tabs (needs P6 and `thread_id` on
the wire), then the P4 gate.

## Housekeeping

The `agent` fixture created an agent per test and never removed it, so the
database had grown to **1060 agents / 988 sessions / 8337 events** — one pile
per `pytest` run, roughly 25 agents at a time. The UI made it obvious: the
sessions table was a wall of identical rows named `t`.

Cleared down to the work worth keeping (the 13 hand-named verification agents,
plus `sesn_e0df…8773` "react check"): **14 agents / 13 sessions / 340 events**.

The leak itself is closed. `store.agents.purge()` deletes an agent and
everything downstream — sessions first, because `sessions.agent_id` has no
`ON DELETE CASCADE` on purpose — and the fixture now calls it on teardown. Two
consecutive suite runs leave the row counts unchanged.

`purge` is housekeeping, not product: no API route reaches it.
