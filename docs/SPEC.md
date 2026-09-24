# 06-platform — spec

Spec only, to start. `05-project` is the product; this is the runtime it
should have been standing on.

## What we are building

A runtime that runs agents **as data**. An agent is a row, not a Python
function. A workspace is a resource, not a column on a chat. A run is an
append-only event log, not a generator's yields.

The log is the **source of truth**. Conversation state is a projection of
it, not a second store that has to be kept in step.

`05-project` becomes the first product on it: Lovable is *one consumer*,
not the whole system. That constraint is the point — a platform with no
consumer is a design exercise, and we happen to have built the consumer
first.

Modelled on Claude Managed Agents (beta `managed-agents-2026-04-01`,
reference read 2026-09-22), with most of its surface deliberately
unbuilt — see **What we are not building**.

Assumption until told otherwise: this is a course module. The target is
the smallest thing that teaches the shape, not something other people's
products actually run on. That decides P4's scope and nothing else.

## The confusion this module exists to remove

"Session", "thread", "run" and "turn" are used interchangeably, so systems
end up with one `chats` table doing five jobs. They have different
lifetimes, different cardinalities, and different failure modes.

| | what it is | lifetime | cardinality | we have |
|---|---|---|---|---|
| **agent** | a definition: model, prompt, tools | versioned, permanent | 1 agent : N threads | a Python function |
| **session** | the run: a workspace + everything in it | project lifetime | 1 session : N threads | `chats`, conflated with thread |
| **thread** | a context window + its history | persists across turns | 1 thread : N turns | a string (`thread_id` + `ns`) |

The one that carries everything else:

> **A session is a workspace. A thread is a context window.**

A sandbox belongs to exactly one session and is never shared. That kills
the shared-sandbox question outright: the only way to get a second head
onto one filesystem is a second thread.

Upstream this is two resources — an `environment` holding reusable
sandbox config, referenced by many sessions that each still get their own
box. We keep the semantics and drop the resource: one sandbox template
means the config has nothing to vary, so it collapses to
`sessions.sandbox_id`. See API.md, *Deviations*.

Disk is shared and belongs to the session; context is isolated and
belongs to the thread. Every other rule in this spec is a consequence.
It is why compaction is a *thread* event (a context window is the thing
that fills), why multiagent means more threads rather than more sessions
(you want another head over the same files), and why delegation is
message passing rather than return values (two isolated context windows
cannot share state, so the only way to move information between them is
to send a message — which is also what keeps a subagent's 200k tokens of
tool output out of the coordinator's context).

## Evidence from this repo that each is a real gap

- **Agent is code, not data.** `App(factory=agent.build)` — one agent per
  server process. `agent.SYSTEM_PROMPT` is a module constant, and
  `system_prompt_for(chat)` derives the agent's identity from a *product*
  row (`chat.fixture`). There is no way to run two agents, or to ask
  which version of a prompt produced a result.
- **The sandbox has no lifecycle of its own.** `chats.sandbox_id` being a
  column on the conversation is fine — that is where it belongs — but
  nothing records whether the box is running, stopped or gone, so
  `delete()` has to order sandbox-kill before row-delete purely because
  the row is the only thing that names it. A session with a `status` and
  an observable sandbox makes that ordering a consequence rather than a
  rule someone has to remember.
- **Thread exists, but only as a string.** LangGraph's `thread_id` is
  already a context window — that name is correct and worth keeping.
  Subagents are `checkpoint_ns` path prefixes, so the parent/child
  relation is parsed out of `"/".join(ns)` rather than joined.
- **Events do not exist.** `05-project/TRACES.md` designs them; nothing
  is built, and `cli.py` has no `trace` command. Today a run's facts
  exist only as SSE frames that are rendered and dropped.

## Identity

```
agent_id        definition + version
session_id      the run            (== trace_id on the eval path)
thread_id       context-isolated stream; the multiagent axis
processed_at    the order; a sequence number wearing a timestamp
```

Two calls worth writing down, because both were argued and could flip:

- **There is no `turn`.** Two `user.message` events can land inside one
  `status_running … status_idle` period, and a period can contain zero
  model requests. Both observed (`FINDINGS.md` §1). A steerable agent has
  activity periods, not turns — which is why the platform has no turn
  resource, and why we have no `turn_id`.
- **`session_id == trace_id` on the eval path.** One task, fresh agent,
  no continuity: a session with exactly one activity period.

## Event vocabulary

`{domain}.{action}`, where the domain names the **author** of the event —
not the role the content plays on the wire (tool results travel as `user`
role; that is a red herring).

- `user.*` — only the human's side: the message, the interrupt, the gate
  decision.
- `agent.*` — the agent and its runtime. Pre-built tool execution is the
  platform's act, so tool results are `agent.*`.
- `session.*` — the run's lifecycle and its threads' lifecycles.
- `span.*` — model inference markers. **Not tool calls** — those are
  `agent.tool_use` / `agent.tool_result`.

Implemented:

| Event | Fires when |
|---|---|
| `user.message` | a turn begins |
| `user.interrupt` | stop mid-execution |
| `user.tool_confirmation` | approve/deny a gated call (P5) |
| `agent.message` | agent response content |
| `agent.tool_use` | tool invoked; carries `evaluated_permission` from P5 |
| `agent.tool_result` | its result, stored whole |
| `agent.thread_message_sent` / `_received` | delegation (P5) |
| `agent.thread_context_compacted` | history compacted to fit the window |
| `session.status_running` / `_idle` | `_idle` carries `stop_reason` |
| `session.status_terminated` | archived, or terminal error |
| `session.error` | typed error |
| `session.usage` | cumulative session totals |
| `session.updated` | a session field changed; only the changed fields, applies next turn |
| `session.thread_created` | a thread was spawned |
| `session.thread_status_running` / `_idle` / `_terminated` | per-thread, cross-posted to the primary stream |
| `span.model_request_start` / `_end` | `_end` carries token counts |

Stream-only, never persisted: token deltas, `activity` labels, `done` /
`preview` terminators. If it is not a fact an operator would want to
reconstruct next Tuesday, it does not go in the table.

## Ordering

Order is assigned at emission, never inferred at read.

- **`processed_at` is the order.** The platform assigns consecutive
  single-microsecond increments to events emitted together, so it is a
  sequence number in timestamp clothing. It stays monotonic even across
  concurrent threads in a multiagent session (`FINDINGS.md` §2).
- **No `seq` column.** An earlier draft had one per thread, plus a second
  per-session counter for NULL-thread events, plus a scope-dependent
  sort. All of it reimplemented what `processed_at` already guarantees.
- `UNIQUE (session_id, processed_at)` is the double-write guard.
- **An interrupt does not race.** From P4 it is an event appended to the
  log, and its position is the disambiguation.

## State is a projection

Consequences of the source-of-truth decision, all of them binding:

- **Content is stored verbatim.** `user.message` and `agent.message`
  carry content *blocks*, not `text` — thinking and reasoning blocks
  included, in their original order. `04-memory/SPEC.md`'s rule ("stored
  verbatim or not at all") now applies to this table, because this table
  is what gets replayed into the next request.
- **Nothing is truncated.** `05-project/TRACES.md`'s 2000-char tail was justified by
  "content lives in checkpoints." It doesn't any more. Display truncates;
  storage does not.
- **Events are neither sampled nor TTL'd.** They are state. That is the
  price of the decision: the log sits on the hot path of every turn and
  grows without bound.
- **Two projections, one log.** `to_messages()` feeds the next model
  request; `to_trace()` feeds the graders. Both read `ORDER BY processed_at`.

### What runs the loop

**Decided: hand-rolled.** A plain loop over the Messages API — no
framework, no graph, no checkpointer, not even the SDK's `tool_runner`.

That makes "we don't need checkpoints" literally true rather than "no
second store". There is no `BaseCheckpointSaver` to implement, no
`Checkpoint` blob to stash, no channel semantics to reproduce. The events
table is the only store, and `to_messages()` is the only way state
becomes a request. `HARNESS.md` has the contract and the loop's shape.

What it buys beyond one less dependency: **a durable pause is free.**
P4's gate needs a turn to stop mid-flight and resume in another process
hours later — exactly what a library that owns the loop cannot give you.

## Components

Dependencies point **downward only**. The harness never imports the
store; the API layer never imports the model client. Every arrow crossed
the wrong way is the contract leaking.

```
  api/            HTTP: routes, validation, SSE
    agents.py  sessions.py  events.py  threads.py
        |
  runtime/        drives a turn; owns the lease
    worker.py     claim -> status_running -> step -> append -> status_idle
    sweeper.py    expired leases, dangling pairs, rescheduled
        |
        +--------------+------------------+
        |              |                  |
  harness/         projections/        store/
    loop.py          messages.py         schema.sql
    client.py        trace.py            events.py   (append, read)
    tools.py         transcript.py       sessions.py agents.py
    pure:                                dumb:
    events in, events out                rows in, rows out
        |
  tools/           what the agent can actually do
    bash.py        file ops later
        |
  sandbox/         E2B: create, reconnect, exec, kill
```

Plus `cli.py` at P7 — a reader over the log, not a surface.

Three rules that keep it honest:

- **`harness/` is pure.** Events in, events out. No database handle, no
  HTTP, no sandbox lifecycle. Testable against a recorded log with
  nothing running.
- **`store/` is dumb.** It appends rows and reads rows. It
  does not know what a turn is.
- **`runtime/` is the only place that knows both.** Turn bracketing,
  lease, recovery. Logic landing anywhere else is in the wrong file.

`06-platform/harness/` shares a name with the repo-level `harness/`, and
that is safe only because **this module imports nothing from the repo
root.** No `sys.path.insert(0, "..")`, the way `05-project/agent.py`
does. `projections/trace.py` therefore defines its own trace shape rather
than returning `harness.trace.Trace` (schema 3), which was built for a
different event model anyway.

The cost is that `03-evals` graders do not read these traces for free. If
that is wanted later, the adapter belongs in `03-evals` — reading this
module's events — so the dependency still points inward. Renaming the
repo's `harness/` would touch 14 files across five modules to buy the
same thing backwards.

Carried over from `05-project` rather than rebuilt: `sandbox.py` and
`db.py`'s connection-pool setup, including the `autocommit` lesson.
Nothing else — the loop, the state store and the streaming layer are all
written here.

## The inversion

P4 is what makes this a platform rather than an app: **events arrive
inbound.** Today `App.send` is a generator — the log is an output. When
`user.message` and `user.interrupt` are appended to the same table the
runtime reads from, the log becomes the interface. Cancellation stops
needing an in-memory run-id set, because an interrupt lands at a
position like everything else.

## What we are not building

Permission policies beyond a single gate, the MCP connector, skills,
vaults, memory stores, budgets, webhooks, scheduled deployments, files,
GitHub, outcome evaluation (`user.define_outcome`,
`span.outcome_evaluation_*`), advisors. That is most of the real
platform's surface and none of its core.

Outcome evaluation is the one worth revisiting: a declared goal, checked
in cycles until `satisfied`, is exactly Lovable's "did I build what they
asked" problem. It is out of scope here, not out of interest.

## Slices

**The tradeoff, stated once: scope is sacrificed for an end-to-end
working product.** So the phases are vertical, not horizontal — each is a
thinner or wider version of the *whole* path, never a layer built alone.
P1 touches every table and every endpoint, badly. Later phases make it
good.

- **P1 — walking skeleton. BUILT.** Runs end to end: `POST /v1/agents` →
  `POST /v1/sessions` → `POST .../events` → a hand-rolled loop calls Muse
  Spark, runs `bash` in a per-session directory, appends every event →
  read back as events, SSE, or a transcript. 17 tests, no network. The
  lease and the sweeper landed here too, not at P3, because the moment
  there are two processes a missing lease is a correctness bug. One turn, end to end: create an agent,
  create a session (sandbox up), `POST user.message`, the loop runs one
  tool in the sandbox, events land in the table, `GET /events` and the
  SSE stream read them back. One agent, one implicit thread, one tool
  (`bash`), no versions, no budget, no gate, no pagination.
- **P2 — many turns.** The session idles and wakes. `to_messages()`
  rebuilds the model's input from the log alone — where the
  events-are-the-state decision either holds or doesn't.
- **P3 — interrupt and lifecycle. BUILT.** `user.interrupt`, the full status
  set, `session.error`.
- **P4 — the gate.** Permission policies, `requires_action` and its
  `event_ids` worklist, `user.tool_confirmation`. The durable pause
  `HARNESS.md` is shaped around.
- **P5 — agent versions and overrides.** `agent_versions`,
  `agent_overrides`, the resolved snapshot.
- **P6 — threads and multiagent.** `session_threads` rows, delegation,
  cross-posting.
- **P7 — the reader.** `trace` over the log: span tree, usage, cost.

**The UI is built** (`ui/`, built to `ui/dist` and served at `/`): Agents and Sessions, four
screens, no build step. It is a consumer — see `docs/UI.md`.

**The API is the surface.** Endpoints are the product; an SDK or a CLI is
something anyone can build on top of them, so neither is in scope.
`HARNESS.md` is the contract for what runs a turn underneath.

**Not doing, deliberately:** porting `05-project` onto this, and sandbox
volumes or any persistent filesystem — a session gets a plain sandbox
that dies with it. Both revisitable once something works end to end.

## Checkpoint

You can pass this module when you can say, from memory:

1. Why a session is a workspace and a thread is a context window, and
   three consequences of that split.
2. Why multiagent needs no new noun.
3. Why there is no turn, and what a steerable agent has instead.
4. What changes when events arrive inbound instead of being yielded.
