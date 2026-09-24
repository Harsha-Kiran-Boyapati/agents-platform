# Conformance target

Claude Managed Agents is this module's **reference implementation**. This
file is not a description of their platform — it is the list of
behaviours ours must reproduce, each one confirmed against the live API
so we are copying what it *does*, not what its docs say.

Read a row as: *the reference does X (verified) → we must do Y → it is
specified in Z → built at phase P.*

**Method.** `/tmp/claude-501/probe/{probe,verify,verify2,verify3}.py`
against `managed-agents-2026-04-01`, 2026-09-24. Re-running them is the
regression test for "did the reference change". Behavioural traces are in
`FINDINGS.md`; this file is the obligations they create.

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
