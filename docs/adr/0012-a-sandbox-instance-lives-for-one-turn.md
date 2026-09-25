# A sandbox instance lives for one turn

A session owns a **handle** to filesystem state, never a container. Each turn
starts a fresh instance seeded from that handle, and ends by snapshotting it,
storing the new handle and throwing the machine away. The instance that ran turn
three is not the instance that ran turn two, and nothing depends on it being.

This is what ADR-0011 implies once you take it seriously. If the state of a
sandbox is its filesystem, then the machine is an implementation detail of
*running*, and the durable thing to store is a pointer to the files. We were
storing a pointer to the machine.

Measured on E2B before committing to it: create 0.6s, snapshot 1.0s,
**create-from-snapshot 0.8s**, against turns that spend seconds in model
latency. Snapshots are self-contained — deleting a parent leaves its children
readable — so keeping only the latest is safe.

## What it removes

**Nothing can leak.** An instance never outlives the turn that made it, so the
6322 abandoned directories that motivated #17 cannot recur. What accumulates
instead is one snapshot per session, replaced each turn, with the previous
discarded after the new one is stored — in that order, so a crash between leaks
a snapshot rather than losing a session's files.

**A sandbox cannot be found dead.** `sandbox_unavailable` terminated a session
when a long-lived box had vanished. There is no long-lived box. A handle that no
longer resolves starts an empty instance, the tool reports what it found, and
the agent decides — the same shape as every other tool failure (ADR-0009's
refusals, and the mid-tool death in #10).

**`alive` and `pause` are gone from the contract**, which is now four verbs:
`start(handle) -> instance`, `execute`, `close(instance) -> handle`,
`discard(handle)`. The split between machine and state is in the types, so it
cannot be forgotten at a call site.

**Creating a session provisions nothing.** A sandbox is started lazily, before
the first tool call of a turn, so a session that only ever talks never has one —
and session creation cannot fail because a sandbox provider is having a bad
minute.

## Consequences

The turn's instance id lives in **workflow state**, not on the session row. It
is the durable kind for exactly one turn, which is exactly its lifetime, and
putting it on the row would be reintroducing a machine's id to a table that owns
state. It travels to `run_tool` as an argument.

`close_sandbox` runs on every exit from the loop including the failing one: a
turn that errored still wrote files, and abandoning the container would lose
them and keep billing.

A fresh container per turn also means no cross-turn contamination — a process
left running, a shell variable, a poisoned PATH — none of it survives, because
only the filesystem does.

Two bugs found while building it, both worth naming. `local.execute("")`
resolved to the directory holding *every* instance, so a caller that forgot to
start one ran in the shared parent and saw another turn's files; it is now
refused. And a `NameError` in **workflow** code is not a crash but an infinite
workflow-task retry — a missing import hung the suite rather than failing it,
which is a failure mode worth recognising on sight.
