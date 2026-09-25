# Tasks

**Canonical home: [GitHub Issues](https://github.com/Harsha-Kiran-Boyapati/agents-platform/issues).**
Migrated there 2026-09-25. This file is not the list any more — it holds the
rules the list follows, because those belong in the repo where an agent picks
them up without network access.

## The map

```
#1  T10  concurrent appends drop events    bug, decision  ──blocks──▶ #11
#2  T1   cap tool output before append     task           ──blocks──▶ #9
#3  T2   session budget ceiling, USD       task
#4  T3   reconcile cost with the provider  task           live-only
#5  T4   prove the total order             task           closed by #1
#6  T7   Idempotency-Key on POST           task
#7  T9   consolidate the docs              docs           wide refactor
#8  T11  rename ThreadTurn, or don't       decision
#9  T5   unfixable overflow fails loudly   task, blocked  blocked by #2
#10 T6   kill the worker, finish anyway    task
#11 T8   the gate                          task, blocked  blocked by #1
```

`#1 → #11` is the edge that matters: multiagent means concurrent writers in one
session, so building the gate on an append path that drops 0.5% of events would
bake the defect in.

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

## Deferred decisions

Open in `docs/hk-decisions.md`, blocking nothing in `ACCEPTANCE.md`. Listed so
they are visible without looking like work in flight. Deferred 2026-09-25.

- what happens to files and artifacts generated in a session
- what happens to a sandbox's filesystem after the session ends
- is the LLM router a separate component
- what happens when the chosen model is down
- what is logged, as distinct from what is evented
- how retries are stored (partly answered by `session.status_rescheduled`)

Settled decisions are ADRs, in `docs/adr/`. Eight so far.
