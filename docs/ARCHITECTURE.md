# Architecture — how the platform works, as built

A technical reference for the system as it exists, checked against the code on
2026-11-20. Where this disagrees with a journal doc (`TEMPORAL.md`, `RUNTIME.md`,
`SANDBOX.md`), this and the code win; where it disagrees with `API.md`, `API.md`
wins for wire shapes. For *why*, read `docs/adr/`. For the vocabulary, `CONTEXT.md`.

**Contents**

1. [What it is](#1-what-it-is)
2. [Processes and layers](#2-processes-and-layers)
3. [The data model](#3-the-data-model)
4. [The event log](#4-the-event-log)
5. [A message, end to end](#5-a-message-end-to-end)
6. [The turn loop](#6-the-turn-loop)
7. [Tools and the permission gate](#7-tools-and-the-permission-gate)
8. [The sandbox lifecycle](#8-the-sandbox-lifecycle)
9. [Failure and recovery](#9-failure-and-recovery)
10. [Context, compaction and cost](#10-context-compaction-and-cost)
11. [Identity, ownership and limits](#11-identity-ownership-and-limits)
12. [Reading the log: projections and streaming](#12-reading-the-log-projections-and-streaming)
13. [Deployment and configuration](#13-deployment-and-configuration)
14. [Known limits](#14-known-limits)
15. [Where things are in the code](#15-where-things-are-in-the-code)

---

## 1. What it is

A runtime that runs **agents as data**. An *agent* is a row (model, system prompt,
permissions). A *session* is one run of it. A client posts a message; the platform
calls a model, lets it run shell commands in an isolated sandbox, and appends
everything that happens to an **append-only event log** that clients read back.

Three decisions shape everything else:

- **The log is the only store.** Session state, the transcript, the cost, the
  model's input, even "what is the agent waiting for" are all *computed from the
  events*, never kept beside them (ADR-0001).
- **A turn is a Temporal workflow.** Durability, retries and "this tool ran
  exactly once" are the workflow engine's job, not ours (ADR-0003).
- **The sandbox is disposable.** A box lives for one turn; what a session keeps
  between turns is a snapshot of its filesystem and nothing else (ADR-0012).

It is built to the *behaviour* of Claude Managed Agents as a conformance target —
same resources, event names and stop reasons — and does **not** depend on it
(`docs/REFERENCE.md` records what that obliged us to copy). It is a runtime and an
HTTP API; the web UI is one consumer of it.

**What it is not:** it has no memory stores, file uploads or outputs API yet
(issues #20–#22); it runs one tool (`bash`); and multi-agent threads exist in the
schema but are never spawned (see [Known limits](#14-known-limits)).

---

## 2. Processes and layers

Six containers on one machine (`docker-compose.yml`), plus two external services.

```
  browser / consumer
          │ HTTPS :443
      ┌───▼───┐
      │ caddy │   the only public listener; TLS, redirect, no response buffering
      └───┬───┘
          │ 127.0.0.1:8080
      ┌───▼────┐  signal-with-start   ┌──────────┐
      │  api   │─────────────────────▶│ temporal │   durable workflow state
      │ REST + │                      └────┬─────┘
      │  SSE + │                           │ task queue "sessions"
      │  UI    │                      ┌────▼─────┐   HTTPS    ┌────────────┐
      └───┬────┘                      │  worker  │───────────▶│ OpenRouter │ model
          │ SQL                       │ workflow │            └────────────┘
          │                           │   + all  │   HTTPS    ┌────────────┐
      ┌───▼──────┐◀────── SQL ────────│activities│───────────▶│ E2B        │ sandbox
      │ postgres │                    └──────────┘            └────────────┘
      └───▲──────┘
          │ pg_dump nightly
      ┌───┴────┐
      │ backup │
      └────────┘
```

| service | role | notes |
|---|---|---|
| **api** | REST under `/v1`, the SSE stream, the built UI | Starlette. Starts nothing in the background: no sweeper, no scheduler (`api/server.py`). |
| **worker** | Runs the workflow and every activity | Same image as the API, different command (`python -m harness.worker`). `TEMPORAL_MAX_ACTIVITIES` (20) bounds concurrent activities. |
| **temporal** | Durable execution | `temporalio/auto-setup`: fine for a showcase, not for production — it keeps its state in the application's Postgres. |
| **postgres** | The event log and every table | Also holds Temporal's own state. |
| **caddy** | HTTPS | `prod` profile only. Everything else binds `127.0.0.1`. |
| **backup** | Nightly `pg_dump`, seven kept | `prod` profile only. Same machine as the database. |

The agent's shell does **not** run in any of these containers. It runs in E2B
(or, for local development, in a directory under `srt` confinement).

### Layering

Code imports downward only, and two of the arrows are enforced by who is allowed to
import what:

```
   api  ──▶  store ◀── projections          (HTTP edge; Postgres; pure views)
    │
    ▼
  harness  ──▶  tools  ──▶  sandbox          (the loop; tool assembly; the box)
```

- **`sandbox/`** is imported by `tools/` and nothing else. The harness decides *that*
  a tool runs and never learns *where*.
- **`harness/step.py`, `compact.py`, `gate.py`** are pure: they take events and
  return decisions. The only module that touches the database *and* the model is
  `harness/activities.py`, which is the glue the workflow calls.
- **`projections/`** are pure functions over event lists. They never read the
  database themselves.

---

## 3. The data model

Five tables, in `store/schema.sql`, all created idempotently on API start.

| table | holds | key facts |
|---|---|---|
| `agents` | One row per agent | `current_version`, `archived_at`, `owner` |
| `agent_versions` | Immutable configuration snapshots | `(agent_id, version)`: model, system, tools, permissions, metadata. A version is minted **only when configuration changes**. |
| `sessions` | One row per run | `status` (`idle`/`running`/`terminated`), `agent_snapshot` (the config **frozen at creation**), `fs_snapshot` (the sandbox handle), `budget`, `usage`, `owner`, `archived_at` |
| `session_threads` | Lines of conversation in a session | Exactly one *primary* thread per session today (see §14). Its id is the Temporal workflow id. |
| `events` | The log | `UNIQUE (session_id, processed_at)`; `processed_at` NULL means "never happened" |
| `api_keys` | Invite keys | `key_hash` (SHA-256, never the secret; NULL for an email-only invite), `email` (unique among live invites), `spend_cap_cents`, `spent_deleted_usd`, `revoked_at` |
| `logins` | What a browser holds after Google sign-in | `token_hash` (SHA-256), `key_id` (the owner) **or** `admin_email` for an admin, `expires_at`; deleted with the key |

Ids are prefixed random strings: `agent_`, `sesn_`, `sthr_`, `sevt_`, `key_`
(`store/ids.py`).

**A session runs the agent as it was when the session was created.** Editing the
agent afterwards mints a new version but does not change a running session; a
session can also carry per-session `overrides` (model, system, tools).

**Nothing derived is stored.** `sessions.usage` and `sessions.status` are caches
that the workflow keeps current, but totals are recomputed from the log on every
close (`activities._totals`), and "what is waiting on a human" is computed from
events (`harness/gate.py`). If a cache and the log disagree, the log is right.

---

## 4. The event log

### Order

`processed_at` is the order — a timestamp, but really a sequence number. Each new
event gets `max(processed_at) + 1µs` for its session, so positions are strictly
increasing even for events emitted in the same instant. There is no `seq` column and
no per-turn id: **a turn exists, but events cannot be grouped into turns**, because
a turn's boundaries move when the user interrupts (`CONTEXT.md`, ADR-0002).

Two writers computing the same "next" position collide on the unique constraint.
`store/events.py::_positioned` retries the statement (which re-reads `max()`) up to
8 times; under 16 concurrent writers this measured one retry in 4,800 appends
(ADR-0008).

### Queued versus happened

An event sent by a client is stored with `processed_at = NULL`. That means it has
**not happened**: no reader may treat it as part of the conversation. It happens
when the workflow *applies* it (`apply_input`), which stamps `processed_at` and so
gives it a position. This is why a message sent mid-turn waits its turn, and why the
transcript can show it as *queued* without folding it into the conversation.

### Event families

| family | emitted by | examples |
|---|---|---|
| `user.*` | clients | `user.message`, `user.interrupt`, `user.tool_confirmation` |
| `agent.*` | the loop | `agent.message`, `agent.tool_use`, `agent.tool_result`, `agent.tool_result_cleared`, `agent.thread_context_compacted` |
| `span.*` | the loop | `span.model_request_start` / `_end` — the end carries the provider's cost, token counts and the idempotency key |
| `session.*` | the workflow | `session.status_running` / `_idle` / `_terminated`, `session.thread_status_*`, `session.usage`, `session.error`, `session.status_rescheduled`, `session.updated` |

The `stop_reason` on `session.status_idle` is how a client learns why a turn ended:
`end_turn`, `max_tokens`, `requires_action` (with the `event_ids` it is waiting on),
`budget_reached`, or `max_steps_reached`. An interrupt ends a turn with `end_turn` —
the reference has no interrupt-specific reason.

### Idempotency

- **Client sends** can carry an `Idempotency-Key`; it is stored per event
  (suffixed per event within one POST) under a unique index, so a retried POST does
  not queue a second copy.
- **Model requests** carry a key stable across Temporal retries and distinct across
  turns. `span.model_request_end` holds it, so an activity retried after the model
  answered *returns the logged answer instead of paying again*.

---

## 5. A message, end to end

```
 client                api                     temporal / worker                 external
   │ POST /v1/sessions/{id}/events                                                    
   ├──────────────▶ auth → ownership → limits                                          
   │                queue event (processed_at = NULL)  ── 202 ──▶ client              
   │                spawn_turn: signal-with-start                                     
   │                  workflow_id = thread_id ─────────▶ ThreadTurn.run                
   │                mark session running                  open_turn        brackets the thread
   │                                                       close_dangling   answer any orphaned tool call
   │                                                       apply_input      queued → happened, in order
   │                                                       ┌─ loop ───────────────────────────────┐
   │                                                       │ gate · maybe reduce · call_model ────┼──▶ OpenRouter
   │                                                       │ start_sandbox (first tool only)      │
   │                                                       │ run_tool × N (parallel) ─────────────┼──▶ E2B
   │                                                       └──────────────────────────────────────┘
   │                                                       close_sandbox   snapshot → kill → new handle
   │                                                       close_turn      idle + usage
   │ ◀── SSE: every event as it is appended ──────────────  more_input?  ── yes ─▶ continue-as-new
```

1. **The edge.** The auth middleware resolves who is calling and refuses someone
   else's session with a 404 (§11). The send handler validates, applies the
   running-session limit, and queues the event. It returns **202** — accepted, not
   done.
2. **The doorbell.** `worker.dispatch` does *signal-with-start* against workflow id
   `thread_id`: deliver to the turn already running, or start one. There is no window
   between "is one running?" and "start one". The signal carries no payload — it is
   a doorbell, not a letter. The event is already durable in Postgres.
3. **Exclusivity** comes from the workflow id: Temporal permits one running workflow
   per id, so a thread cannot have two turns at once. There is no lease table.
4. **The turn runs** (§6) and appends events as it goes. A client tailing the SSE
   stream sees each as it lands.
5. **Hand-over.** After closing, the workflow asks the log whether input is queued
   and unprocessed (`more_input`). If so it **continues as new** — a fresh workflow
   run on the same id that applies the waiting input. This is what answers a message
   sent behind an interrupt, or arriving mid-turn. It asks the *log*, not the signal,
   because a doorbell can be rung into a turn that is already ending.

If Temporal is unreachable when a message arrives, the event is stored but no turn
starts, and the API still answers 202. It is picked up the next time anything
dispatches for that session. See §14.

---

## 6. The turn loop

`harness/workflows.py::ThreadTurn.run`. One execution is one turn: from the thread
going `running` to going `idle`.

### Opening

`open_turn` marks the thread and session running and returns what the loop decides
with (agent config, context window, budget, and the last request's token count).
`close_dangling` answers any tool call left without a result with an error. `apply_input`
marks queued input processed **up to a `user.interrupt`**, which it leaves queued.

### Each step

A **step** is one model request plus the tool calls it asks for. Per step:

1. **Interrupted?** If an interrupt was seen, stop (`end_turn`).
2. **Gate** (§7). Calls answered by a human run; calls still awaiting one pause the
   turn with `requires_action`.
3. **Compact?** If the last request used more than 70% of the context window, reduce
   context first (§10).
4. **Call the model** (`call_model`). On context overflow: reduce and retry, at most
   twice. On budget exhaustion: stop with `budget_reached`. Other errors end the
   session (§9).
5. **No tool calls?** The turn ends with the model's own stop reason.
6. **Gate again** over the new calls; ungated ones run, gated ones wait. The sandbox
   starts here if it has not yet (§8).
7. **Run the tools in parallel** (`run_tool` per call). One failing does not abandon
   the others: they have side effects and are owed an answer.

### Closing

Every exit — normal, interrupted, errored — runs `close_sandbox` first, then
`close_turn` (marks the interrupt processed, emits `session.thread_status_idle` and
`session.usage`, and ends the session bracket when the last thread goes quiet).

### Constants

| | value | why |
|---|---|---|
| `RUNAWAY_STEPS` | 100 | A backstop, not a bound. The bound is the budget. Reaching it stops with `max_steps_reached`. |
| `COMPACT_AT` | 0.7 | Share of the window that triggers reduction |
| `MAX_COMPACTIONS` | 2 | Compacting twice and still overflowing is not a size problem |
| Output ceiling | 8192 tokens | `PLATFORM_MAX_TOKENS`; per agent `model.max_tokens`. Reasoning models spend it thinking first. |

### Activity timeouts (`harness/workflows.py`)

| class | start-to-close | overall cap | attempts | heartbeat |
|---|---|---|---|---|
| bookkeeping (`SHORT`, `REPAIR`) | 10s / 30s | 2 min | 5 | — |
| model request | 120s | 10 min | 3, backoff 1.5s ×2 up to 120s | 30s |
| tool | 60s | 60s | **1** | 30s |
| context reduction | 120s | 5 min | 2 | — |

Tools get exactly one attempt because they are not idempotent: a failure is
answered *in the conversation* and the agent decides, never retried behind its back.
Inside the sandbox each command also has its own **30-second limit**
(`execute(..., timeout=30.0)`), so a longer command comes back as a timeout error.

---

## 7. Tools and the permission gate

**One tool exists: `bash`** (`tools/bash.py`) — run a command in the turn's sandbox,
return `(text, is_error)`. The tool result carries no exit code or duration, matching
the reference.

**Results are capped before they are logged** (`harness/tools.py::cap`): 64 KiB, kept
as 40% head and 60% tail with a marker, because the end of a command's output is
where its error is. The cap is applied before the append because the log is
permanent — once an oversized result is stored every reader pays for it forever.

### The gate

Each agent has `permissions`: a map from tool name (or `*`) to `auto`, `always_ask`
or `always_deny`. Most specific wins; the default is `auto`.

- **`always_deny`**: the call is answered with an error and never runs.
- **`always_ask`**: the call waits. The turn ends with `requires_action` and the
  event ids it is waiting on. A client answers with `user.tool_confirmation`
  (`approve`, or `deny` with an optional message); the next turn runs or refuses it.

The gate is **enforced in `run_tool`, not only decided upstream**: a denied call, or
one still awaiting a human, must not run because a scheduling bug routed it there —
the side effect is the thing being prevented. What is waiting is a worklist
*computed from the log* (`gate.awaiting`, `gate.answered`) rather than state kept
beside it (ADR-0009).

---

## 8. The sandbox lifecycle

### The contract

`sandbox/__init__.py` — four operations, and the types say which thing is which:

| | |
|---|---|
| `start(handle \| None) → instance` | Begin a box from stored filesystem state. `None` means no state yet. |
| `execute(instance, command, timeout=30) → (output, is_error)` | Run a command. **Never raises**: an unreachable box is an error result the agent can read. |
| `close(instance) → handle \| None` | Snapshot the filesystem, discard the machine, return the new handle. `None` means the snapshot failed. |
| `discard(handle)` | Forget stored state. Idempotent. |

A **handle** names filesystem state and outlives any machine; an **instance** is a
running box. A session stores a handle (`sessions.fs_snapshot`) and **never an
instance** (ADR-0011, ADR-0012). The state of a sandbox *is* its filesystem. Running
processes, shell variables and a modified `PATH` do not survive a turn.

The backend is chosen by `PLATFORM_SANDBOX`: `local` (default) or `e2b`. An unknown
value raises rather than silently falling back. The compose file defaults to `e2b`:
anything reachable over a network must not run the agent's shell on the host.

### One session, over time

```
 session created          nothing provisioned.            fs_snapshot = NULL
 ───────────────────────────────────────────────────────────────────────────────
 turn 1 begins            the model may only talk — no box is ever created for that
 first bash call          start_sandbox(None)  ──▶  an empty box
 more bash calls          each: reconnect, push the deadline out, run (≤ 30 s)
 turn 1 ends (ANY exit)   close_sandbox: snapshot ──▶ kill the box
                          store the new handle on the session ──▶ THEN discard the old
 ───────────────────────────────────────────────────────────────────────────────
 turn 2 begins            nothing yet
 first bash call          start_sandbox(handle)  ──▶  a NEW box restored from the snapshot
 ...                      (the box that ran turn 1 is gone; nothing depends on it)
 ───────────────────────────────────────────────────────────────────────────────
 session deleted          discard(handle)
```

The box's id lives in **workflow state** for exactly one turn — durable, which is why
a worker dying mid-turn does not lose track of it. The session row never holds one.

**Why lazily.** A session that only ever talks never provisions a box, and creating a
session cannot fail because a sandbox provider is having a bad minute.

**Why the new handle is stored before the old is discarded.** A crash between the two
leaks one snapshot instead of losing a session's files.

**Why snapshot every turn rather than keep the box.** It removed a class of bug: a
leaked box (6,322 abandoned directories motivated this), a box found dead at the start
of a turn (`sandbox_unavailable`), and cross-turn contamination.

### E2B backend (`sandbox/e2b.py`)

| | |
|---|---|
| Create | `Sandbox.create(template=handle, timeout=900, lifecycle=…, network…)`; if the handle fails to restore, an empty box |
| Timeout | `E2B_SANDBOX_TIMEOUT`, default **900 s**. Pushed out by another 900 s on every command, so it bounds *idleness*, not a turn's length |
| At timeout | **Pause**, filesystem only (`on_timeout: pause`, `keep_memory: False`) — **not** kill, which is E2B's default and silently lost a long turn's files |
| Resume | `connect()` resumes a paused box, so the next command works |
| Network | **Denied** unless allow-listed: `PLATFORM_SANDBOX_HOSTS`, defaulting in compose to `pypi.org`, `files.pythonhosted.org`, `registry.npmjs.org`. E2B requires `deny_out: [0.0.0.0/0]` alongside any `allow_out` domain; the allow-list then wins |
| Close | `create_snapshot()` then `kill()` |
| Snapshots | E2B snapshots capture **memory as well as files**. The platform relies only on the files. |

### Local backend (`sandbox/local.py`)

A directory per instance under `PLATFORM_SANDBOX_ROOT` (default `/tmp/agents-platform`):
`live/` (running instances), `state/` (handles), `profiles/` (`srt` configs, outside
the instance they confine), `run/` (per-instance scratch).

- **Isolation** comes from Anthropic's Sandbox Runtime (`srt`): `sandbox-exec` on
  macOS, `bubblewrap` on Linux. Reads under `$HOME`, `/Users`, `/home` and `/root` are
  denied except for the instance itself, writes are allowed **only** in the instance
  (and its scratch directory), and network is denied unless hosts are listed. System
  directories such as `/usr` remain readable, which a shell needs to run at all. Without `srt` it falls back to a bare subprocess with a scrubbed
  environment — mitigation, not isolation, and it says so.
- The environment is an **allow-list** (`PATH`, `LANG`, `LC_ALL`, `TZ`), with `HOME`
  pointed at the instance, so provider keys in the host environment never reach a
  command.
- A snapshot is a **copy of the directory**. Links are copied as links and never
  followed: the copy runs in the worker, outside `srt`, so following a link would let
  an agent read a file it is denied by linking to it in one turn and reading it in
  the next. This was a real two-turn escape and is covered by a regression test.
- Cost scales with **file count, not bytes**: copying 200 MB took 0.23 s as one file
  and 19 s as 40,000 small ones (a `node_modules` tree), and is paid at both ends of
  every turn.

### What goes wrong in the sandbox, and what happens

| situation | result |
|---|---|
| A handle can no longer be restored | An **empty box**; the turn continues. Nothing in the log records that files were lost, so the agent finds out when a file it expects is missing. |
| The snapshot fails at the end of a turn | `close` returns `None`; the session **keeps its previous handle**; the worker logs a warning. That turn's file writes are lost. |
| The box vanishes mid-turn | The command returns `sandbox error: …` as a tool error; the agent reads it and decides. |
| The worker dies mid-turn | The workflow resumes on another worker holding the same instance id; the box is closed when the turn ends. |
| A command runs past 30 s | A timeout error result. |

---

## 9. Failure and recovery

### The four model failures

Every provider failure is classified once, in `harness/client.py::classify`, and the
class survives the process boundary as a Temporal error type.

| class | meaning | what happens |
|---|---|---|
| `ModelUnavailable` | transient: no response or a timeout, **408, 425, 429, 500, 502, 504**, or any other 5xx | retried (3 attempts); each attempt is its own span; `session.status_rescheduled` is emitted |
| `ContextOverflow` | a **400** whose message says the context or prompt is too long | compact and re-step, up to 2 times; then `session.error` `context_overflow` |
| `ModelRejected` | any other 4xx: the request itself is bad | terminal; `session.error` `model_request_failed` |
| `ProviderError` | **our** account or configuration: **401, 402, 404, 503** (bad key, no credit, unknown model, no provider for it) | terminal; `session.error` `provider_unavailable` — kept distinct so our failure never renders as the user's request being rejected |

`BudgetReached` is not a failure: the turn closes normally with `budget_reached` and the
session stays resumable.

A terminal error ends the session: `session.error`, then `status_terminated`. Nothing
resurrects a terminated session.

### Surviving a dead worker

Temporal keeps the workflow history; another worker picks it up. What it must repair:

- **A tool call with no result.** `close_dangling` answers it with
  `interrupted: worker restarted` rather than re-running it — its side effects may
  already have happened, and the agent is better placed than we are to decide whether
  to retry. A call held at the gate is skipped: that is a pause, not a dangling call.
- **A model request that was in flight.** Its span carries a key; if the answer was
  logged, the retry returns it without paying again. A dangling span *start* is visible
  evidence that we may have been billed for a request we never recorded.

Acceptance step 5 checks this on the live deployment with a real `SIGKILL` of the
worker container mid-command: the session completes and the command ran once.

### Not covered

There is **no sweeper** and no scheduled job. The recovery above is all in the
workflow and its activities. A message whose dispatch failed waits for the next
dispatch (§5, §14).

---

## 10. Context, compaction and cost

### Compaction

The model's input is a **projection** of the log (`to_messages`), so shrinking it
never edits the log. Reduction is cheapest first:

1. **Clear old tool results** — free. All but the most recent 3 become
   `[tool result cleared to reclaim context]`, recorded as `agent.tool_result_cleared`.
2. **Summarise** — a model call, only if clearing was not enough. A sectioned summary
   (task, decisions, files and state, commands, outstanding, next step) is appended as
   `agent.thread_context_compacted`; the last 6 events are replayed verbatim and the
   original request is pinned.

The trigger is a **measurement, not an estimate**: the last `span.model_request_end`
carries the provider's own `input_tokens`. It is seeded from the log at the start of
each turn, so a conversation that ends turns near the window compacts *before* it
overflows. `read_for_model` reads from the last compaction onward, so cost stays
bounded by the window rather than by session age.

### Cost

- **The provider prices the tokens.** Each request records the cost the provider
  reported and its `generation_id`; there is no rates table, which would drift
  (ADR-0004). A live test reconciles the sum against OpenRouter's own ledger, which is
  eventually consistent by six to ten seconds.
- **`list_cost`** = model cost + a runtime charge of **$0.08 per session-hour**,
  metered on `running` only. The runtime figure is the reference's SKU, notional here.
- **Money** is integer cents as a string with a currency, rounded **up**, from an
  exact `Decimal` sum — never a float, never rounding each request.
- **A session `budget`** (`max_list_cost`) is checked **before** each model request,
  so it bounds spend rather than reporting it. It cannot be exact: the next request's
  cost is unknown until the provider answers, so a session can finish marginally over.
- **A key's cap** (§11) is checked at the same point, across everything the key owns.

---

## 11. Identity, ownership and limits

ADR-0013 and ADR-0014. Two kinds of caller:

- **Admin** — either the configured `PLATFORM_API_TOKEN` (for scripts), or a Google
  account listed in `PLATFORM_ADMIN_EMAILS`, which signs in like anyone else and is the
  admin. Sees and does everything, with no cap and no ceiling. With the
  variable unset, `/v1` is **open** and the server says so at startup; that is for local
  development only.
- **An invite key** — one person the admin has let in, reached by a `plat_…` secret
  (shown once; only its SHA-256 is stored), by **Google sign-in** for an invited email,
  or both. An invite by email has no secret.

**Google sign-in** (`api/signin.py`, outside `/v1` because it is what you do before you
have a credential). `POST /auth/google {credential}`: Google's library verifies the ID
token (signature, expiry, issuer, **audience = `GOOGLE_CLIENT_ID`**); the address must be
`email_verified` and match a live invite; then the server mints its own login
(`sess_…`, 30 days, SHA-256 in `logins`, one row per device) and sets it as an `HttpOnly`
`SameSite=Strict` cookie, `Secure` behind HTTPS. Google's token is never the credential,
so revoking a key ends all its logins at once. A listed admin address is checked against
the setting on **every request**, not when it signed in, so taking it off the list ends
that login at once; it wins over an invite for the same address. An address nobody invited gets a 403
`not_invited` and no cookie. `POST /auth/logout` ends the login server-side;
`GET /auth/config` tells the page the (public) client id, or null if Google is not
configured, in which case none of this exists and the page asks for the token instead.
`GET /v1/me` says whether the caller is the admin, which only decides which screens are
drawn; the **People** screen (admin only) invites by email, sets caps and revokes.

The credential travels as `Authorization: Bearer …` **or** as a `platform_token`
`SameSite=Strict` cookie, because `EventSource` cannot send headers and the stream is the
UI's main read path.

**Ownership is enforced in one place**: the auth middleware, by path, for every route
under `/v1/agents/{id}` and `/v1/sessions/{id}`. List handlers filter by owner and create
handlers stamp it. A resource that is not yours is a **404, not a 403**. Everything that
predates keys belongs to `admin` through a column default.

| control | default | setting |
|---|---|---|
| Spend cap per key | 100 cents | `PLATFORM_DEFAULT_CAP_CENTS`; per key at creation; changeable with `POST /v1/keys/{id}` |
| Running sessions per key | 2 | `PLATFORM_MAX_RUNNING` |
| New sessions per key per hour | 20 | `PLATFORM_MAX_SESSIONS_PER_HOUR` |
| Ceiling over all guests together | none in code, 1000 cents in compose | `PLATFORM_TOTAL_CAP_CENTS`; never applies to the admin |

The cap counts **model spend only**, summed from the log across all of a key's
sessions, plus what its deleted sessions had spent (so deleting cannot reset it). It is
checked in `call_model`, immediately before a request. Sandbox time is bounded by the
running-session limit and the timeout, not metered against the cap.

---

## 12. Reading the log: projections and streaming

Three projections, pure functions over events (`projections/`), computed on every read
and never stored:

| projection | for | rule |
|---|---|---|
| `to_messages` | the model | drops queued events; regroups N tool results into one user message; folds a compaction into its summary |
| `to_trace` | the inspector | spans and what they produced |
| `to_transcript` | people | grouped by **speaker** with gap dividers, never by turn; queued events are their own *queued* blocks; an interrupt and a termination are their own markers |

**Streaming.** `GET /v1/sessions/{id}/events/stream` tails the log (polling every
0.4 s), stamps each event with its `processed_at` as the SSE `id`, and hangs up after the
session has been quiet for a few rounds. The browser reconnects with `Last-Event-ID`, so
a reconnect resumes where it left off rather than replaying the whole log.

**Pagination** is keyset on `(created_at, id)` with opaque cursors that carry their sort
order; list endpoints are paged (agents 20, sessions 50, events 100; maximum 200).

---

## 13. Deployment and configuration

`docker compose up` runs the four core services. `--profile prod` adds Caddy and the
backup job. Every published port is bound to `127.0.0.1` except Caddy's 80 and 443 —
Docker's own firewall rules bypass `ufw`, so a bare `7233:7233` would have exposed
Temporal's control plane. `deploy/deploy.sh` ships the committed code and restarts;
`deploy/smoke.py` runs the eight acceptance steps against a live URL.

**Public documentation.** `deploy/build_docs.py` renders a chosen set of pages (this
reference, `API.md`, the glossary, `ACCEPTANCE.md` and the ADRs) to static HTML when the
image is built, and the app serves it at `/docs/` **without a token** — only `/v1` is
guarded. The journals are deliberately not on the list. The pages ask search engines not
to index them. A checkout that never built them simply has no `/docs` route.

Every service carries `restart: unless-stopped`, enforced by a test: without it a reboot
brought back the API and left Postgres and Temporal down.

### Configuration

| variable | default | purpose |
|---|---|---|
| `PLATFORM_DATABASE_URL` | — | Postgres connection |
| `TEMPORAL_ADDRESS` / `TEMPORAL_NAMESPACE` | `localhost:7233` / `default` | Temporal |
| `TEMPORAL_MAX_ACTIVITIES` | 20 | concurrent activities per worker |
| `PLATFORM_API_TOKEN` | unset = open | the admin credential |
| `OPENROUTER_API_KEY` | required | the model provider |
| `PLATFORM_MAX_TOKENS` | 8192 | default output ceiling |
| `PLATFORM_SANDBOX` | `local` (`e2b` in compose) | sandbox backend |
| `PLATFORM_SANDBOX_HOSTS` | empty (registries in compose) | outbound allow-list, **both** backends |
| `PLATFORM_SANDBOX_ROOT` | `/tmp/agents-platform` | local backend's directory |
| `E2B_API_KEY` | — | E2B backend |
| `E2B_SANDBOX_TIMEOUT` | 900 | seconds of idleness before a box pauses |
| `PLATFORM_DEFAULT_CAP_CENTS` / `PLATFORM_MAX_RUNNING` / `PLATFORM_MAX_SESSIONS_PER_HOUR` | 100 / 2 / 20 | invite-key policy |
| `PLATFORM_TOTAL_CAP_CENTS` | unset = none (1000 in compose) | ceiling over all guests together |
| `GOOGLE_CLIENT_ID` | unset = no Google sign-in | the OAuth web client id; public |
| `PLATFORM_ADMIN_EMAILS` | unset = none | comma-separated Google addresses that sign in as the admin |
| `PLATFORM_PORT` / `PLATFORM_DOMAIN` / `POSTGRES_PASSWORD` | 8080 / — / `platform` | compose |

---

## 14. Known limits

Stated plainly, because a reference that hides them is worse than none.

- **One tool.** Only `bash`. No file tools, no web, no MCP.
- **One thread per session.** The schema and the status brackets support child threads
  (multi-agent), but nothing spawns one.
- **No background sweeper.** If Temporal is unreachable when a message arrives, the
  event is stored and the API still answers 202; the turn starts the next time anything
  dispatches for that session. The API does not tell the client.
- **Nothing persists across sessions.** A session keeps its own filesystem between
  turns, but there are no memory stores, uploads or outputs API (#20–#22): a new session
  always starts empty, and there is no way to give an agent a file except by having it
  write one.
- **A lost snapshot is silent.** The next turn starts with an empty filesystem and
  nothing in the log says why.
- **Paused sandboxes.** A box paused at timeout resumes on the next command. How long
  E2B keeps a paused box nobody returns to is undocumented, so a leaked one is possible.
- **Commands are limited to 30 s**, and tool results to 64 KiB.
- **Backups are on the same machine** as the database. Losing the server loses the log.
- **Temporal's `auto-setup`** is a showcase choice, not a production one.
- **No signup or recovery.** The admin invites each person by hand, by email or key; there is no self-service account. Google sign-in matches on the invited email, not on Google's stable account id.
- **The cap counts model spend only**, and can be overshot by requests in flight.

---

## 15. Where things are in the code

| to understand | read |
|---|---|
| The loop, retry policy, error mapping | `harness/workflows.py` |
| Every step the workflow calls | `harness/activities.py` |
| One model request | `harness/step.py`, `harness/client.py` |
| Compaction | `harness/compact.py` |
| The permission gate | `harness/gate.py` |
| Dispatching a turn | `harness/worker.py` |
| The log | `store/events.py`, `store/schema.sql` |
| Projections | `projections/` |
| The HTTP edge | `api/server.py`, then one module per resource |
| The public documentation site | `deploy/build_docs.py`, mounted by `api/server.py::docs_routes` |
| Auth, ownership, limits | `api/auth.py`, `api/limits.py`, `store/keys.py` |
| The sandbox contract and backends | `sandbox/__init__.py`, `sandbox/e2b.py`, `sandbox/local.py` |
| Cost | `projections/cost.py`, `docs/COST.md` |
| Why a thing is the way it is | `docs/adr/` |
