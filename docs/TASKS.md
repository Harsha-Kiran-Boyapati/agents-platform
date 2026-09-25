# Tasks

**Canonical home: [GitHub Issues](https://github.com/Harsha-Kiran-Boyapati/agents-platform/issues).**
Migrated there 2026-09-25. This file is not the list any more — it holds the
rules the list follows, because those belong in the repo where an agent picks
them up without network access.

## The map

```
#1  T10  concurrent appends drop events    CLOSED         fixed, ADR-0008
#2  T1   cap tool output before append     CLOSED
#3  T2   session budget ceiling, USD       CLOSED         acceptance step 8
#4  T3   reconcile cost with the provider  CLOSED         acceptance step 7
#5  T4   prove the total order             CLOSED         test now passes
#6  T7   Idempotency-Key on POST           CLOSED
#7  T9   consolidate the docs              CLOSED         12 files -> 8
#8  T11  rename ThreadTurn, or don't       decision
#9  T5   unfixable overflow fails loudly   CLOSED
#10 T6   kill the worker, finish anyway    CLOSED         acceptance step 5
#11 T8   the gate                          CLOSED         ADR-0009
```

`#1 → #11` was the edge that mattered, and #1 is now fixed, so the gate is
unblocked. Kept in the map as the record of why it was sequenced that way.

## The rules

**A task earns a place only by closing a step in `ACCEPTANCE.md`** or holding an
invariant one depends on. Nothing else. That is what retired the P1–P7 phase
model, which had been overtaken: the two largest things built in the first week,
Temporal and cost, were in no phase at all.

**Five fields, always.** *Why* — the decision it settles, linked to an ADR.
*Done when* — a named test, never a feeling; a task without one is how the gate
stayed "next" for three days. *Touches* — files, so ownership conflicts surface
before they happen. *Blocked by* — issue numbers. *Owner* — a worktree.

**Vertical slices.** Each cuts a narrow but complete path through every layer
and is demoable on its own. A wide mechanical change (#7) is the exception:
sequence it expand–contract instead of forcing it into one commit.

**Owners.** `be` = `agents-platform` on `main`, which holds the one database.
`fe` = `agents-platform-fe` on `frontend`. Everything currently open is `be`.

## Tests

`pytest` runs the fast, deterministic suite. `pytest -m live` runs the ones
needing a real provider. The split is on **speed and repeatability**, not cost:
a network round trip makes a result depend on someone else's uptime, and a suite
you hesitate to run is one you stop running.

## Deploy

`docs/DEPLOY.md` was assessed on 2026-09-25 and deleted once its content
became issues #12-#16. The blocker it found: the sandbox runs `shell=True` on
the host, so the build cannot go behind a public URL until #13 replaces it.
#12 (environment scrub) and #14 (one bearer token) are done; #13 (E2B) and #15
(compose) are done and a real turn has run on the deployed stack; #16 (build the
UI) is the last one. #11, the gate, is built.

## Deferred decisions

Open in the list below, blocking nothing in `ACCEPTANCE.md`. Listed so
they are visible without looking like work in flight. Deferred 2026-09-25.

- what happens to files and artifacts generated in a session
- what happens to a sandbox's filesystem after the session ends
- is the LLM router a separate component
- what happens when the chosen model is down
- what is logged, as distinct from what is evented
- how retries are stored (partly answered by `session.status_rescheduled`)

Settled decisions are ADRs, in `docs/adr/`. Eight so far.
