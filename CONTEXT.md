# agents-platform

A runtime that runs agents as data: an agent is a row, a session is a run, and
an append-only event log is the only store. This is the glossary. Decisions
live in `docs/adr/`; the wire contract lives in `docs/API.md`.

## Language

### The resources

**Agent**:
A named configuration an agent run is started from — model, system prompt,
tools. Not a running thing.
_Avoid_: assistant, bot, model, persona

**Agent version**:
An immutable snapshot of one agent's configuration. Minted only when the
configuration changes.
_Avoid_: revision, config, draft

**Session**:
One run of an agent, owning its conversation and its sandbox for its whole
life.
_Avoid_: conversation, run, job, project, task

**Thread**:
A line of conversation inside a session. Multiagent is many threads in one
session, never many sessions.
_Avoid_: subagent session, child session, branch

**Sandbox**:
The place a tool's side effects land. Belongs to one session and dies with it.
_Avoid_: environment, container, workspace, VM

**Environment**:
Reserved and deliberately unused. Upstream it is reusable sandbox
configuration; we have one template, so there is nothing to vary. See
`docs/adr/0005`.

**Eval**:
Reserved and deliberately unused. If it ever exists here it is a feature
*consumers* use to test the agents they build, not machinery we use to test the
platform — that is what the test suite and `ACCEPTANCE.md` are for. Deferred
because grading only ever reads the log, so nothing decided now forecloses it.

**Owner**:
The person a resource belongs to. What a key creates is its own, and nobody else
can see it -- not even that it exists. The admin owns everything that predates
keys.
_Avoid_: user, tenant, account

**Invite key**:
One person the admin has let in. It identifies them and carries their spending cap.
They reach it with a secret the admin hands over, or by signing in with the Google
account whose email the admin invited, or both. There is no signup: nobody becomes
a person without the admin choosing them.
_Avoid_: API key, token, account

**Guest**:
Any owner but the admin. Each guest has a cap of their own, and all guests together
share one ceiling. The admin has neither.
_Avoid_: user, member

### Time and activity

**Turn**:
The stretch of one thread's activity, from going running to going idle. A turn
is what a worker drives, what an interrupt ends, and what `ThreadTurn` is named
after.
_Avoid_: period, run, activation, exchange

**Turn id**:
Does not exist, and this is the distinction that matters. A turn has no
identity: there is no `turn_id`, and events cannot be grouped into turns, which
is why the transcript groups by speaker with gap dividers instead. The concept
is fine; the handle is what a steerable agent cannot have, because a turn's
boundaries move as the user interrupts and redirects.

**Step**:
One model request plus the tool calls that request asks for. A turn is one or
more steps.
_Avoid_: iteration, cycle

### The log

**Event**:
The atom of state. Append-only, and the only thing that is stored.
_Avoid_: message, record, log line, entry

**Processed**:
An event that has happened, and therefore has a position in its session's
order. An unprocessed event has *never happened* — it is not pending, and no
reader may see it.
_Avoid_: pending, applied, committed

**Projection**:
A view computed from the log on every read and never stored. `to_messages`,
`to_transcript` and `to_trace` are the only three.
_Avoid_: cache, materialised view, snapshot, checkpoint

**Compaction**:
Folding earlier events into a summary so the model's context fits, recorded as
an event like everything else. Clearing old tool results is its cheap first
tier.
_Avoid_: truncation, pruning, trimming

### Outside

**Reference**:
Claude Managed Agents, which this platform is measured against and does not
depend on. Behaviour we copy is evidenced in `docs/REFERENCE.md`.
_Avoid_: upstream, the API, Anthropic, the real one

**Consumer**:
Something built on this platform's HTTP API. The UI is one; a Lovable-like
product would be another.
_Avoid_: client, tenant, user
