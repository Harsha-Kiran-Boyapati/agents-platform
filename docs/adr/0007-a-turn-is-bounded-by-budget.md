---
status: accepted — amended 2026-09-25, superseding this ADR's own first argument
---

# A turn is bounded by budget

A turn ends when the model stops asking for tools, when the user interrupts, or
when the session has spent its `max_list_cost`. A model request times out at 90s
per attempt and a tool call at 30s, but nothing caps the turn as a whole by a
clock, and nothing caps it by a step count either.

**This ADR originally said "bounded by steps and budget, not by a wall clock",
and half of that was wrong.** The argument against a clock was that it kills a
legitimate ten-minute build while a step limit "only kills a loop, which is the
thing actually worth killing". The second clause does not hold: a step limit
cannot tell progress from looping. A tight two-step error cycle and a
legitimate twenty-step refactor both hit the limit and both die identically. It
was the same arbitrary-threshold mistake one level down, and `MAX_STEPS = 8` was
tight enough to have truncated real work.

The budget is the non-arbitrary bound. It is denominated in the thing anyone
actually cares about, it scales with what the task is worth, and since ADR-0004
it is already recorded per session from what the provider charged. The reference
agrees and is the reason this was noticed: its four stop reasons are `end_turn`,
`requires_action`, `retries_exhausted` and **`budget_reached`** — there is no
step-limit variant at all.

`RUNAWAY_STEPS = 100` survives as a backstop rather than a bound: a session with
no budget configured must not be able to spend forever. It is deliberately high
enough that hitting it means something is wrong.

## Consequences

The check runs *before* a request, in the `call_model` activity, so the ceiling
bounds what we spend rather than reporting what we spent. It cannot be exact —
the next request's cost is unknown until the provider answers, so a session can
finish marginally over. Bounding it exactly would mean predicting cost from a
rates table, which ADR-0004 rejects for stronger reasons than this one.

`budget_reached` is a **stop reason, not an error**: the turn closes normally,
the session goes idle, and raising the ceiling makes it resumable. Routing it
through the error path would have terminated the session and lost that.

A budget can only be changed while the session is idle. Raising a ceiling
mid-turn would change the answer to a question the running turn has already
asked.
