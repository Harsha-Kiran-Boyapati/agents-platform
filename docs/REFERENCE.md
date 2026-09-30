# The reference: what it does, and what that obliges us to

Claude Managed Agents is this platform's conformance target, not a
dependency. This file is both halves of that: the behaviour observed live,
and the obligations each observation created. They were two files and every
new observation needed editing both.

**A journal.** Observations are dated and are not corrected — an entry
records what the reference did when it was probed. The one normative
document here is `API.md`.

---

# Part one — obligations

Claude Managed Agents is this module's **reference implementation**. This
file is not a description of their platform — it is the list of
behaviours ours must reproduce, each one confirmed against the live API
so we are copying what it *does*, not what its docs say.

Read a row as: *the reference does X (verified) → we must do Y → it is
specified in Z → built at phase P.*

**Method.** `/tmp/claude-501/probe/{probe,verify,verify2,verify3}.py`
against `managed-agents-2026-04-01`, 2026-09-24. Re-running them is the
regression test for "did the reference change". Behavioural traces are in part two below; part one is the obligations they create.

**Models.** The reference runs Claude only, so verification used
`claude-haiku-4-5`. **Our harness is tested with Muse Spark 1.3
Contributor on OpenRouter** — we own that client, so we are not bound to
Anthropic models. Nothing in this file can be checked through OpenRouter,
and nothing in our loop needs to be.

**Cost.** 4¢ for the behavioural probes; everything else was free. Agent
CRUD, versioning, overrides, archive/delete and all listing run no model,
and a session created without `initial_events` starts idle at zero cost —
which is most of the session contract, verified for nothing.

---

## Built at P1

The obligations below marked P1 are implemented and covered by
`tests/test_platform.py` (17 tests, model stubbed, no network):
normalised model objects, string-only metadata, idle-on-create, rejected
`initial_events`, resolved overrides alongside stored overrides,
`processed_at` strictly increasing, null-`processed_at` skipped by
`to_messages`, N tool results regrouped into one message, pairing on the
tool_use *event* id, resume from the log alone, exclusive leases, the
sweeper closing a dangling `tool_use` at-most-once, transcript grouping,
synthesised tool spans with unclosed-span reporting, and a flat event wire
shape carrying no storage keys.

Also built and tested: the lease heartbeat, the background sweeper, model
retry with `session.status_rescheduled` / `exhausted` / `terminal`,
interrupt-then-redirect in one call, and `sandbox_unavailable` termination.
The worker takes an injectable `model_call`, so all of it is tested offline —
a test that drives a real model is testing the model's mood, not the worker.

Verified live against the real model as well: `POST /v1/sessions` with
`initial_events` returns **running**, SSE streams 13 events to
`session.status_idle`, and a second turn answers from the log alone.

## Agents

| # | reference behaviour (verified) | our obligation | phase |
|---|---|---|---|
| A1 | create → `version: 1`; a model **string** is normalised to `{id, effort, speed, inference_geo}` | store the normalised form, not the input — the row must answer *what ran* | P1 |
| A2/A3 | a changed update mints a version; a **no-op does not** | diff before writing `agent_versions`; equality is on resolved config | P5 |
| A4 | stale `version` → 409; omitted version → last-write-wins | optimistic concurrency on the version counter | P5 |
| A5 | `versions.list` returns full history, newest first | immutable `agent_versions` rows | P5 |
| A6 | `metadata` values must be strings — 400 on `{"n": 5}` | `JSONB` with a string-value check, not free-form | P1 |
| A7/A8 | metadata **merges per key**; `null` deletes a key | merge semantics, not replace — unlike arrays | P5 |
| A9 | omitted fields preserved; arrays replaced wholesale | per-field update rules, encoded in the handler | P5 |
| A10 | archive sets `archived_at`; new sessions refused (400) | `archived_at` column + a create-time guard | P5 |

## Sessions

| # | reference behaviour (verified) | our obligation | phase |
|---|---|---|---|
| C1 | no `initial_events` → **idle**, zero cost | creating a session must not call a model | P1 |
| C2 | overrides resolve into the snapshot; `id`/`version` still name the base | store `agent_overrides` **and** `agent_snapshot` — neither derives the other | P5 |
| C3 | a pinned version runs that version after the agent moves on | sessions reference `(agent_id, version)`, never "latest" | P5 |
| C4 | `initial_events` accepts only `user.message` / `user.define_outcome` | reject the rest at create, all-or-nothing | P1 |
| C5 | a mid-session update emits `session.updated` **carrying the agent** | the events table is the changelog for snapshot mutation | P2 |
| C6 | only `tools`/`mcp_servers` change mid-session — 400 otherwise | copy the error text; it is the clearest in the API | P5 |
| C7–C9 | archive → `archived_at`, then events refused; delete → 404 | both require idle; no force flag | P2 |
| C10 | `user.interrupt` on an idle session is accepted as a no-op | never an error — interrupt is idempotent | P3 |

## The event log

| # | reference behaviour (verified) | our obligation | phase |
|---|---|---|---|
| D1 | events list ascending by `processed_at`; **sessions list descending** | two defaults; a shared pagination helper is wrong for one of them | P1 |
| D1b | an unprocessed event stays in the log with `processed_at: null` — **forever**, if the session terminates first | **`to_messages()` must skip null-`processed_at` events.** They did not happen | P1 |
| D2 | `types` filter | `WHERE type = ANY($1)` | P1 |
| D3 | cursor pagination, `has_next_page()` / `get_next_page()` | opaque cursors, not offsets | P1 |
| D6 | reusing a cursor under a different `order` → 400 | the cursor encodes its order | P1 |
| §2 | `processed_at` is monotonic **across concurrent threads** | it is the only ordering column; we add no `seq` | P1 |
| §1 | two `user.message` events can sit inside one `running…idle` period; a period can contain zero model requests | **no turn concept anywhere** — not a column, not an event domain, not a grouping in any projection | P1 |
| §4 | N `tool_use` → N `tool_result` events, arriving as runs | pair by `tool_use_id`; regroup into one user message in `to_messages()` | P1 |

## Threads and isolation

| # | reference behaviour (verified) | our obligation | phase |
|---|---|---|---|
| E1 | one primary (`parent_thread_id: null`) + children | partial unique index on `(session_id) WHERE parent_thread_id IS NULL` | P6 |
| E2 | **each thread carries its own resolved agent snapshot** | `agent_snapshot` on the thread, not just an id | P6 |
| E3 | thread `stats` has `startup_seconds`; sessions do not | separate stats shapes | P6 |
| E4 | **child tool events are on the child stream, absent from the session stream** | the session stream is a filtered view, not the union | P6 |
| E5 | child *lifecycle* IS cross-posted | `thread_created` / `thread_status_*` go to both | P6 |
| E6 | cross-posted events carry `session_thread_id`; a thread's own do not | presence of that field is how a reader tells them apart | P6 |
| E7 | `session.usage` follows **thread** idles | emit on thread idle, not session idle | P2 |

## Stop reasons, gate, errors

| # | reference behaviour (verified) | our obligation | phase |
|---|---|---|---|
| F1 | `stop_reason` is an **object** with a `type` | never a `TEXT` column — it carries payload | P1 |
| F2 | `requires_action.event_ids` is a **worklist**; answering one re-emits idle with the remainder | resolution is partial by design; the reader loops | P4 |
| F3 | a **denied** tool still yields `agent.tool_result` with `is_error: true` and a readable reason | our crash-recovery synthetic error is the house style, not a workaround | P3/P4 |
| — | `session.error` → `thread_status_terminated` → `status_terminated`; `retry_status: {"type":"terminal"}` | terminal errors end the session; only non-terminal ones reschedule | P3 |

`session.error`, captured live:

```json
{"type":"session.error",
 "error":{"type":"unknown_error",
          "message":"Environment env_01YbXDi3… not found",
          "retry_status":{"type":"terminal"}}}
```

## The UI

Verified after the API, against the console's own screens. Ours is two
nav items — Agents and Sessions — per `UI.md`.

| reference behaviour (verified) | our obligation |
|---|---|
| transcript groups **by speaker with gap dividers** (`12:26 (1m 11s)`) | the only honest grouping when there is no turn |
| `agent.thinking` → `Thought for 1.3s` | a duration to the next event, never content |
| an unprocessed event renders as a **`Queued`** badge on a greyed block | surface it distinctly; never fold it into the transcript as sent |
| `session.error` renders as a distinct **Error** block, then `Session terminated` | errors are transcript content, not a toast |
| a **dangling environment reference degrades to a bare id + Copy ID**, no error | broken references render, they do not crash the page |
| a terminated session replaces the composer with `Session is archived` | writability is derived from status |
| multiagent adds **thread filter chips** (`probe \| probe-coord`) above the transcript | filter by `thread_id`; the child is a speaker like any other |
| delegation renders as an `@probe` mention block with the task text; the child's reply is its own speaker block with the task quoted | `thread_message_sent/received` are first-class transcript blocks |
| Events tab is `Event · Preview · Time` with a per-type one-line summariser | `preview(event) -> str`, total over event types |
| `session.usage` preview falls back to **truncated raw JSON** | the one place to beat the reference — usage is what operators skim |
| empty inspector tabs show `(empty)` rather than hiding | absent ≠ unloaded |

## Still unverified

- **Compaction** (`agent.thread_context_compacted`) — needs a context
  overflow. Inferred from docs; the event is reserved in our vocabulary
  and the projection rule is decided, so it costs nothing to wait.
- **`session.status_rescheduling`** — every error reached was `terminal`.
  No cheap route to a transient failure.
- **Advisor threads** — out of scope.

## Corrections the reference forced on our docs

1. `seq` and `turn_id` **deleted** — `processed_at` already orders, even
   across concurrent threads, and "turn" does not exist.
2. `session.usage` is per **thread idle**, not per turn.
3. `to_messages()` must skip `processed_at: null`.
4. Sessions and events lists sort **opposite** ways by default.
5. Two of the reference's own doc claims are wrong: an environment
   deletes while sessions reference it, and such a session accepts events
   before failing. Out of scope for us, but they produced the error trace
   above.


---

# Part two — observed behaviour

Everything here was observed, not inferred. Probe script:
`/tmp/claude-501/probe/probe.py`, run 2026-09-24 against
`managed-agents-2026-04-01` with `claude-haiku-4-5`.

| session | what it tested | cost |
|---|---|---|
| `sesn_016DxggQ…` (pre-existing) | baseline turn shape; `session.updated` | 9¢ (already spent) |
| `sesn_013bm8Hck…` | two `initial_events`, mid-run steering, interrupt | ~2¢ |
| `sesn_01ChiYAqx…` | the gate: `requires_action`, partial resolve, deny | 0¢ |
| `sesn_01NB4xQ7C…` | multiagent delegation, cross-thread ordering | 2¢ |

Agents and environments cost nothing to create — only sessions run a model.

## 1. A turn is not a bracket. There is no turn.

The finding that changed the schema. **Two `user.message` events can land
inside one `status_running … status_idle` period**, with no idle between.

Two initial events, one bracket:

```
 0  session.status_running
 2  user.message           "run: echo one"
 5  agent.tool_use  ...  9  agent.message
11  user.message           "run: echo two"      <- no idle before it
...
22  session.status_idle    {"type":"end_turn"}
```

A steering message sent mid-run behaves identically — it is queued and
applied at the next safe point (right after the in-flight `tool_result`),
never forcing a boundary:

```
28  agent.tool_use   bash    (sleep 12)
30  agent.tool_result        …47.152
31  user.message             …47.188   <- absorbed, still running
38  session.status_idle
```

That session ended with **4 running periods, 3 idles, 6 user messages.**
No definition of "turn" survives that. `turn_id` is therefore not a
column, and the projections derive nothing from a bracket.

**And a running period can contain zero model requests.** Resolving one
of two pending confirmations produced a complete `running → idle` cycle
with no span and no message — just a transition to re-publish the
remaining worklist:

```
  running@0 ..idle@10 : model_requests=1  user_msgs=1
  running@12..idle@16 : model_requests=0  user_msgs=0
  running@18..idle@27 : model_requests=1  user_msgs=0
```

## 2. `processed_at` is a total order, even across concurrent threads

In the multiagent session the coordinator and its child interleave on one
stream, and the timestamps are still strictly non-decreasing — verified
by sorting: `processed_at == sorted(processed_at)` is **True**, with 1µs
increments doing the tie-breaking.

That is the whole job `seq` was invented for, so `seq` is gone. Ordering
is `ORDER BY processed_at`, exactly as the platform does it and as its
own list endpoint defaults to.

## 3. The gate

`requires_action` carries every pending call, on **both** the thread and
the session idle events:

```
 5  agent.tool_use       sevt_01QcXG…      two parallel bash calls
 6  agent.tool_use       sevt_01KFfM…
 8  session.thread_status_idle  {"type":"requires_action",
                                 "event_ids":["sevt_01QcXG…","sevt_01KFfM…"]}
10  session.status_idle         (same stop_reason)
```

Answering one re-emits idle with the remainder — a **worklist**, exactly
as documented:

```
11  user.tool_confirmation      allow sevt_01QcXG…
14  session.thread_status_idle  {"type":"requires_action",
                                 "event_ids":["sevt_01KFfM…"]}
```

**A denied call still produces a `tool_result`.** The agent is told, in
words, including the `deny_message`:

```json
{"tool_use_id":"sevt_01KFfM…","is_error":true,
 "content":[{"type":"text",
   "text":"Permission to use bash has been rejected. Rejection message: not allowed"}]}
```

This is worth noting twice, because `RUNTIME.md` proposes exactly this
shape for closing a tool call orphaned by a crash. The platform already
treats "this tool did not run, here is why" as a normal error result
rather than a hole in the transcript.

## 4. Parallel tool calls are N events, not one

Two `agent.tool_use` produce **two** `agent.tool_result` events, paired by
`tool_use_id`, each with its own `is_error`. They arrive as a *run* —
`use, use, … result, result` — never as interleaved pairs.

The wire requires the opposite: all of a batch's results in **one** user
message as N content blocks. So `to_messages()` regroups.

**Do not group by span boundaries.** The placement of `agent.tool_use`
relative to `span.model_request_end` is not stable — before it in the
gate session, after it in the weather session, and `agent.message` lands
on either side too. The stable key is the run of `tool_use` events from
one model request; results are then collected by id.

## 5. Multiagent

Cross-posting is real and selective. On the primary stream:

```
 6  session.thread_created          thr=…m8Jx4x  agent=probe
 7  agent.thread_message_sent
 9  session.thread_status_running   thr=…m8Jx4x
12  session.thread_status_idle      thr=…1Mugbj  (the coordinator, while the child runs)
14  agent.thread_message_received
16  session.thread_status_idle      thr=…m8Jx4x
```

- Child **lifecycle** and **messages** cross-post to the primary stream.
- Child **tool events do not** — the child ran a command and no
  `agent.tool_use` appears here at all. That is the context isolation,
  visible in the log.
- The coordinator **goes idle while its child runs** (event 12), then
  wakes on `thread_message_received`. So a thread idling is not the
  session idling.

`GET /threads` confirms the shape: the primary has
`parent_thread_id: null`, the child points at it, and each carries its
own resolved agent.

## 6. `session.usage` follows *thread* idles, not session idles

In the multiagent session it fired after the child's idle with no
session-level idle anywhere near:

```
16  session.thread_status_idle   thr=m8Jx4x
17  session.usage                            <- no session.status_idle here
21  session.thread_status_idle   thr=1Mugbj
22  session.usage
23  session.status_idle
```

Earlier I wrote "once per turn". It is once per thread idle.

## 7. `session.updated`, and interrupts

A title change emits it, carrying only what changed — and costs nothing,
since no model runs:

```json
{"id":"sevt_011CfMvM…","type":"session.updated","title":"probe-renamed",
 "agent":null,"budget":null,"metadata":{}}
```

Note `metadata` comes back as `{}` rather than `null` when unchanged.

Interrupts behave as documented: the interrupted period ends with
`stop_reason {"type":"end_turn"}` — no interrupt-specific reason — and
the follow-up message starts a fresh running period.

## 8. How the console renders it — a third projection

Read from the Claude Console's own session page for `sesn_016DxggQ…`.
Worth recording because it solves the problem §1 creates: if there is no
turn, what is a transcript grouped by?

**By speaker, with gap markers.** Alternating `User` / `<Agent name>`
blocks, each stamped with the time of its first event. Between activity
periods the console inserts a divider — `12:26 (1m 11s)` — so an idle gap
is *shown* rather than papered over. That is how "no turns" is made
legible: you render the gaps instead of pretending the exchange is
atomic.

Other rendering decisions worth copying:

- **`agent.thinking` becomes "Thought for 1.3s"** — a duration computed
  to the next event, no content. Exactly what the contract says it is:
  a progress signal.
- **Tool calls are cards inside the agent's block**: name, input summary,
  duration, and `↑5.5k ↓131` token deltas. Parallel calls stack as two
  cards — the N-events shape from §4, rendered as N.
- **Token counts attach to the model request that produced them**, from
  `span.model_request_end.model_usage`, shown at the end of each block.
- **Every element has a "Select event" affordance.** The transcript is a
  projection with back-links to the underlying events, not a separate
  record.
- **Two views of one log, side by side:** the panel has a `Session` tab
  *and* a raw `Events` tab, plus `Tools`, `Resources`, `Threads`. A
  transcript and an event list are the same data, projected twice.
- The header renders `stats` and `usage` directly — wall-clock vs active
  duration, cache read / creation / uncached / output split, cost against
  budget — and plots cumulative `list_cost` over time from the
  `session.usage` events.

So the projection set is really three, not two:

```
to_messages(events)    -> what the model sees
to_trace(events)       -> what an operator debugs
to_transcript(events)  -> what a person reads
```

The third is the one a product like Lovable renders, and it needs no
turn concept — only speaker changes and time gaps.

Incidentally the session title in the console reads `probe-renamed`,
which is §7's write showing up in the UI.

## Still unverified

- `session.error` and `status_rescheduling`: no cheap way to force a
  transient failure. Treated as inferred.
- Compaction (`agent.thread_context_compacted`): needs a session long
  enough to overflow a context window.
- Whether `sesn_` ids are k-sortable. Event ids are **not** — checked
  across 45 events, lexicographic order ≠ chronological.

---

# Part three — the persistence model, read 2026-09-25

From the published docs for environments, cloud sandboxes, self-hosted
sandboxes, memory and dreams. Read, not probed, so these are documented claims
rather than observed behaviour — the distinction the rest of this file keeps.

## Four layers, and we had seen one

| layer | what it is | lifetime |
|---|---|---|
| **environment** | reusable *configuration* — packages, networking. No state. | until archived or deleted. **Not versioned** |
| **sandbox** | a per-session *instance*, a fresh Linux container | the session. "Sessions do not share filesystem state" |
| **memory store** | the thing that survives a session | independent; its own resource, API and versions |
| **dream** | periodic consolidation of a memory store | a job producing a *new* store |

The sentence that settles our open question: **"Each session gets its own
sandbox instance, even when multiple sessions reference the same environment.
Sessions do not share filesystem state."** The sandbox is scratch. What crosses
a session boundary is a memory store, attached in `resources[]` and mounted at
`/mnt/memory/<slug>/`, with `mount_path` returned on the resource.

## Environment

`POST /v1/environments` with `name` and `config`. `config.type` is `cloud` or
self-hosted. Cloud config carries `packages` (apt, cargo, gem, go, npm, pip,
applied in alphabetical order, cached across sessions sharing the environment)
and `networking`: `unrestricted` by default, or `limited` with `allowed_hosts`,
`allow_mcp_servers`, `allow_package_managers`.

A session takes `environment_id` as a separate field from `agent`.

Archive makes it read-only and existing sessions continue; delete only works
when no session references it. **Environments are explicitly not versioned** —
"keep your own record of the changes so you can tell which configuration each
session used." Worth noting next to how carefully agents *are* versioned.

Cloud sandbox specs: Ubuntu 24.04, x86_64, up to 8 GB memory, up to 10 GB disk.

## Self-hosted sandboxes are a work queue, not a sandbox API

Orchestration stays with Anthropic; tool execution moves to your infrastructure.
There is **no create/exec/pause/destroy protocol** — a worker polls for work
items and handles them:

```python
async for work in client.beta.environments.work.poller(
        environment_id=..., environment_key=...,
        block_ms=None, reclaim_older_than_ms=2000, drain=True, auto_stop=False):
```

`work.id`, `work.data.id` (the session), `work.secret` (per-session token for
memory access). The worker downloads skills to `<workdir>/skills/<name>/`,
downloads memory stores to `/mnt/memory/<mount_path>/`, runs the toolset, posts
results, syncs memory every 15s by default, and posts a stop signal.

**`reclaim_older_than_ms` is a lease**, at the boundary where an internal
workflow engine cannot reach. We deleted ours for Temporal (ADR-0003); the
reference reaches for the same mechanism exactly where Temporal would not help.

## Memory stores

`memstore_...`, workspace-scoped, a collection of text documents. Attached at
session creation only — "adding or removing one from a running session is not
supported":

```json
{"type": "memory_store", "memory_store_id": "...",
 "access": "read_write", "instructions": "..."}
```

`access` is enforced at the filesystem level. Max 8 stores per session, 10,000
memories per store, 100 kB per memory. A description of each mount is added to
the system prompt automatically.

Every mutation creates an immutable **memory version** (`memver_...`), retained
30 days, with a `redact` endpoint for scrubbing content out of history while
keeping the audit trail. Versions belong to the store, not the memory, so the
trail survives deletion. `content_sha256` preconditions give optimistic
concurrency on edits.

The agent's reads and writes "appear in the event stream as ordinary
`agent.tool_use` and `agent.tool_result` events" — memory is not a separate
event vocabulary.

Two warnings worth carrying: `read_write` is the default, and a prompt injection
can write malicious content that later sessions read as trusted memory; and
network access in `limited` mode is per *host*, not per operation, so an allowed
host can be used to exfiltrate. The documented mitigation for the second is
**setting the bash tool's permission policy to `always_ask` or `auto`** — our
gate (#11), named as a security control rather than a convenience.

## Dreams

`POST /v1/dreams` with `inputs` (one `memory_store` plus 1–100 `sessions`),
`model`, optional `instructions` (4,096 chars). Asynchronous:
`pending → running → completed | failed | canceled`. Produces a **new** output
store; the input is never modified, so a bad result is discarded rather than
undone.

Two things about it matter more than the feature.

It is **memory compaction, one level up from ours.** We fold a session's own
history to fit a context window; this folds many sessions' histories to fit a
memory store. Same shape, different scope, and both non-destructive.

And **a dream runs as an ordinary session** — `dream.session_id` points at it,
and it is archived rather than deleted when the dream ends, so the transcript
stays readable. The platform's own memory-curation feature is an agent running
on the platform. That is the answer to "what would an app on top look like."

---

# Part four — how files get out, read 2026-09-25

Prompted by a session whose output file was still instantly readable 17h 51m
after it was created, with 35.6s of active time. Confirmed in the console's own
network trace, not inferred:

```
GET /v1/files?scope_id=sesn_01JiF8jbr14KQi8w4tMBDFSf&limit=1000
GET /v1/files/file_01Q1kJ53FkB9Q9MimHusNbuz/content
```

**The console does not read the sandbox.** It reads the Files API by `file_id`.
The file stopped living in a sandbox the moment it was written, which is why
seventeen hours of idleness cost nothing to recover from — there is nothing to
recover.

## Three mounts, and a scratch filesystem

| path | what it is |
|---|---|
| `/mnt/session/uploads/<name>` | Files API files mounted **in**, read-only copies. `mount_path` is rooted here; omit it and the file lands at `/mnt/session/uploads/<file_id>`. Max 500 per session |
| `/mnt/session/outputs/` | what the agent writes **out**. Uploaded to the Files API, scoped to the session |
| `/mnt/memory/<slug>/` | memory stores, synced both ways |
| everything else | scratch, and not preserved by anything |

So "the sandbox filesystem persists" is the wrong model. **The durable things are
mounts**, and the working directory is not one of them.

The agent knows this because it is **told**, not because it is confined: "a note
describing each mount is automatically added to the system prompt" — path,
access mode, purpose, and any per-session instructions. Observed in a real
session: asked for a Next.js app, an agent wrote ten files under
`/mnt/session/outputs/weather-app/` and nowhere else. Our version of that
convention is `docs/FILESYSTEM.md`.

## It is an upload, and it is not instant

The docs are explicit, and it is the opposite of magic:

> Files the agent writes to `/mnt/session/outputs/` appear in the list **shortly
> after the agent finishes writing them, sometimes a few seconds after the
> session goes idle**. If an output file you expect is missing, list again after
> a short delay; once it appears in the list, its upload has finished.

Eventually consistent, with the consistency boundary named. What feels instant at
read time is object storage; the cost was paid at write time, asynchronously.

## The latency answer

> Creating a session without `initial_events` registers the session but does not
> start any work; **the environment's sandbox begins provisioning as soon as the
> session is created, so the first tool call does not wait on it.**

That is the whole trick, and it is not clever — it is just early. Provisioning
overlaps with the user thinking, typing, and the first model request. By the
time a tool runs, the box is warm.

**We do the opposite.** ADR-0012 provisions lazily, before the first tool call,
so a session that only ever talks never pays for a sandbox. That is the better
trade for cost and the worse one for latency, and it is a divergence we chose
rather than inherited. Filed as #21.

## What this says about our snapshots

We snapshot the whole filesystem per turn (ADR-0012). The reference appears not
to preserve a working directory at all — it preserves what you put in a durable
mount. That is simpler and it is why `outputs` exists as a distinct path rather
than a convention.

Our design is not wrong: a snapshot gives continuity for *anything* the agent
left lying around, which a mount does not. But it is heavier, and it solves a
problem the reference chose to define away.

# Part five — a probe session, observed 2026-09-30

Session `sesn_01C9KNUizDnynbvD7uuZN3Bg`, cloud environment, one read-write memory
store and one uploaded file. What follows separates **raw tool results** (the
`agent.tool_result` events, read from `/v1/sessions/{id}/events`) from **what the
agent reports its system prompt says** (second-hand, but specific) and from
**inference**. It corrects three things we had written down.

## Resources, as the API returns them

```json
{"type": "memory_store", "name": "test", "access": "read_write",
 "mount_path": "/mnt/memory/test", "instructions": "the store is for testing memory"}
{"type": "file", "id": "sesrsc_...", "mount_path": "/mnt/session/uploads/brochure.pdf",
 "created_at": "2026-09-30T07:08:29Z"}
```

The session was created 2026-09-27; the file resource on 2026-09-30. **An upload
can be attached to a running session**; a memory store cannot. And an upload's
`mount_path` names the *file*, not a directory.

## What the filesystem enforces (raw tool results)

| action | result |
|---|---|
| write `/one.md` | succeeds |
| write `/mnt/one.md`, read it back | succeeds |
| write `/mnt/memory/fictitious/one.md` | `Read-only file system` |
| `rm -rf /mnt/memory/test` | `rm: cannot remove '/mnt/memory/test': Read-only file system` |
| write then `rm` a file in `/mnt/memory/test/` | both succeed |
| write `/mnt/session/uploads/testfile.md` | `dd: failed to open ...: Read-only file system` |
| `rm /mnt/session/uploads/brochure.pdf` | fails, read-only |
| write `/mnt/session/outputs/testfile.md` | succeeds |

Read-only is a **read-only mount** (`EROFS`), per mount family -- not a
permission bit and not a prompt. And it is *only* per family: **`/` and `/mnt`
itself are writable.** The reference does not reserve `/mnt`; it reserves
`/mnt/memory/` (no new stores, no removing one) and `/mnt/session/uploads/`.
Everything outside a mount is governed by the prompt alone -- the agent wrote
`/one.md` without complaint and only apologised when asked about its guidelines.

The `write` tool is `dd` inside the sandbox, so tool writes and bash writes hit
the same enforcement.

## Memory is a FUSE mount, written through per operation

The agent reports its prompt describes `/mnt/memory/` as "Network-backed (FUSE)
storage mounted from a shared remote service", "~100-200 ms per operation", a
"Hard 100 KiB per-file limit", "occasional transient errors", and names "Stale
file handle" as an error to recognise -- `ESTALE`, a network-filesystem error.

Corroborating, from a raw result: `ls -la /mnt/memory/test/` shows
`drwxr-xr-x 1 claude ubuntu 0 Sep 30 07:06 .` -- link count 1, size 0, mtime of
"now", which is how a FUSE directory typically presents.

**This corrects part four and `FILESYSTEM.md`.** We believed memory was copied in
and synced out. That is the *self-hosted* worker (download, sync every 15s);
the cloud mounts the store and every write is an API call. Same conflation as
before, and the user's instinct -- "any write should go directly to the memory
store" -- is what the cloud does, at the finest grain there is.

It also refutes our "why not a network filesystem" argument as stated. Its
disqualifying point was that a shared filesystem cannot mediate a write. That is
true of NFS or EFS and false of FUSE, whose every operation *is* a call to a
process we write -- which can version, attribute, enforce the 100 KiB limit and
refuse a bad path. What remains true are the costs: latency per operation,
transient errors, and a daemon inside the sandbox holding a store credential.

## The working filesystem appears to survive a two-day idle gap

Inference, from one raw result. On 2026-09-30, `ls -la /mnt/memory/test/` listed
its parent as `drwxr-xr-x 3 root root 4096 Sep 27 14:02 ..`. The session was
created `2026-09-27T14:02:11Z`. A sandbox built fresh on the 30th would have made
that directory on the 30th; it carries the 27th's mtime. So the filesystem
created with the session was still there after 2 days 16 hours idle -- kept
alive, or paused and resumed, not rebuilt. It also means provisioning happened at
session creation, before the first message (#21).

What this does not show: that files *the agent* wrote survive, since none were
written on the 27th. The definitive test costs nothing -- `/one.md` and
`/mnt/one.md` were written on 2026-09-30 07:01Z. Ask the same session, a day or
more later, whether they still exist.
