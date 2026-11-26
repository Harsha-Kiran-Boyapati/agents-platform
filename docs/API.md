# API reference — tables and endpoints

Modelled on Claude Managed Agents, beta `managed-agents-2026-04-01`.
Verified against the `anthropic` Python SDK **1.7.0** type definitions
(`anthropic/types/beta/**`), not just the prose docs. Where the two
differ, the SDK types win — they are the wire contract.

**No runtime types appear here.** No checkpointer keys, no graph
namespaces, no framework vocabulary in any table or endpoint. The events
table is the state (ADR-0001), so there is
nothing to key against a foreign store.

## Conventions

- **Id prefixes**, from the SDK docstrings: `agent_`, `sthr_`
  (session thread), `sevt_` (session event). Sessions: `sesn_` — four letters, verified against a live session, not `ses_`.
- **`metadata` is `Dict[str, str]`** everywhere — string values only, not
  arbitrary JSON. Modelled as `JSONB` with a string-value check.
- **Timestamps** are RFC 3339. Every event has `processed_at`, which is
  **nullable on events you send** (null while queued) and non-null on
  events the platform emits.
- **Pagination** is cursor-based: `data`, `next_page`, `prev_page`, with
  `limit` and `order`. A cursor encodes its request's order; reusing it
  under a different `order` is a 400.
- **Event listing sorts differently from everything else.** Sessions list
  `desc` (newest first); `GET /v1/sessions/{id}/events` defaults to
  **`asc`, chronological**, and both its ordering and its time filters
  are measured against **`processed_at`** — despite the flags being
  spelled `--created-at-*` in the `ant` CLI. A reader that assumes
  `desc`, or that filters on a creation time, is wrong on both counts.
- **Archive vs delete.** Archive is read-only and leaves running sessions
  alone. Both are states, so `archived_at` is a column.

### The event envelope is minimal

This is the biggest thing the SDK teaches. A wire event is:

```python
class BetaManagedAgentsAgentMessageEvent(BaseModel):
    id: str                    # 'sevt_...'
    content: List[Content]
    processed_at: datetime
    type: Literal["agent.message"]
```

That is all. **No `session_id`, no `thread_id`, no `seq`, no `agent_id`.**
Context is carried by the connection you read from, not by the event.
Thread attribution appears only as an optional `session_thread_id`, and
only when an event has been **cross-posted** from a child thread to the
primary stream — it is empty on the thread's own events.

So our rows carry storage keys the wire type does not. The wire shape is
a projection of the row, not the other way round.

## Tables

### `agents` + `agent_versions` — P1

Stable id, version counter. An update mints a new version only when the
config actually changes.

```sql
CREATE TABLE agents (
    id               TEXT        PRIMARY KEY,        -- 'agent_01HqR2k7vXbZ'
    name             TEXT        NOT NULL,
    current_version  INTEGER     NOT NULL,
    archived_at      TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE agent_versions (
    agent_id     TEXT        NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    version      INTEGER     NOT NULL,
    model        JSONB       NOT NULL,   -- ModelConfig: {id, effort, speed, inference_geo}
    system       TEXT,
    description  TEXT,
    tools        JSONB       NOT NULL DEFAULT '[]',  -- toolset | mcp_toolset | custom, by "type"
    mcp_servers  JSONB       NOT NULL DEFAULT '[]',
    skills       JSONB       NOT NULL DEFAULT '[]',  -- anthropic | custom, by "type"
    multiagent   JSONB,                              -- resolved roster
    metadata     JSONB       NOT NULL DEFAULT '{}',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (agent_id, version)
);
```

`tools` and `skills` are **discriminated unions on `type`** in the SDK
(`UnionDiscriminator("type")`), which is why they stay JSONB rather than
being normalised into columns. `multiagent` is documented as "resolved
coordinator topology with a concrete agent roster" — it is stored
*resolved*, with roster members already pinned to versions.

### `sessions` — P2

```sql
CREATE TABLE sessions (
    id                   TEXT        PRIMARY KEY,    -- 'sesn_016DxggQ'
    title                TEXT,
    agent_id             TEXT        NOT NULL REFERENCES agents(id),
    agent_version        INTEGER     NOT NULL,
    agent_overrides      JSONB,                      -- what the caller asked for; NULL if none
    agent_snapshot       JSONB       NOT NULL,       -- what actually runs; mutates mid-session
    sandbox_id           TEXT,                       -- this session's box; NULL when stopped
    status               TEXT        NOT NULL,       -- rescheduling|running|idle|terminated
    usage                JSONB       NOT NULL DEFAULT '{}',
    stats                JSONB       NOT NULL DEFAULT '{}',
    budget               JSONB,
    resources            JSONB       NOT NULL DEFAULT '[]',
    metadata             JSONB       NOT NULL DEFAULT '{}',
    archived_at          TIMESTAMPTZ,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

**Three agent columns, three different questions.** An override is
session-scoped by construction: it never touches the agent resource and
never mints a version, so it cannot live on `agents` without leaking into
every other session that references that agent.

| column | answers |
|---|---|
| `agent_id` + `agent_version` | which definition was this built from |
| `agent_overrides` | what the caller asked to change, at creation |
| `agent_snapshot` | what is actually running, right now |

Neither one alone is enough:

- **Overrides replace, they never merge** — "a tools override must list
  every tool the session should have" — and the resolution rules are
  fiddly (a `model` override drops the agent's `effort`; clearing `tools`
  is a 400 when `skills` is non-empty). So the snapshot is not
  reconstructible by patching the base.
- **The snapshot mutates after creation.** `POST /v1/sessions/{id}` can
  replace `agent.tools` and `agent.mcp_servers` mid-session — those two
  and nothing else. After that, no delta-from-base describes what runs.

A trap in the SDK: `BetaManagedAgentsSessionAgent` is documented as
"Snapshot of the `agent` at `session` creation time", but
`session.updated` carries a fresh one. The docstring is stale — treat the
snapshot as *current*, not creation-time.

The changelog for those mutations is the **`session.updated`** event,
carrying only the fields that changed (`agent`, `budget`, `metadata`,
`title`) and applying **from the next turn**. So `agent_snapshot` is the
current value and the events table is its history — the same
source-of-truth rule as everything else here.

Four corrections the SDK forced:

- **`title` is on the session.** I had removed it as a product concern.
  The platform has it, so we do.
- **No `sandbox_id`.** The sandbox is never exposed. What *is* exposed is
  `resources`: a union of `github_repository`, `file` and `memory_store`
  — things mounted into the session, not the box itself. **Applied**
  2026-09-25, ADR-0011: the column stays, the wire shape drops it.
  `resources` is not built.
- **No `stop_reason` column.** Stop reasons live on events, not on the
  session resource. A session's "why did it stop" is read from its last
  `session.status_idle`.
- **`usage` is rich**, not two integers: `input_tokens`, `output_tokens`,
  `cache_read_input_tokens`, `cache_creation` (broken down by cache
  lifetime), `server_tool_use` (per-tool counts), `list_cost`, and
  `active_seconds`. Kept as JSONB so it can't silently lose a field.

`stats` is separate from `usage` and means something subtly different:
`stats.active_seconds` sums each thread's own active time, while
`usage.active_seconds` counts overlapping concurrent threads **once**,
because that is what runtime cost is priced on.

### `session_threads` — P3

```sql
CREATE TABLE session_threads (
    id                TEXT        PRIMARY KEY,       -- 'sthr_1a4'
    session_id        TEXT        NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    parent_thread_id  TEXT        REFERENCES session_threads(id),
    agent_id          TEXT        NOT NULL REFERENCES agents(id),
    agent_version     INTEGER     NOT NULL,
    agent_name        TEXT        NOT NULL,   -- = agent_snapshot->>'name'; 'anthropic.advisor' reserved
    agent_snapshot    JSONB       NOT NULL,   -- a thread carries its OWN resolved agent
    status            TEXT        NOT NULL,
    stats             JSONB       NOT NULL DEFAULT '{}',  -- + startup_seconds, which sessions lack
    archived_at       TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX threads_one_primary ON session_threads (session_id)
    WHERE parent_thread_id IS NULL;
```

A live `GET /threads` shows the thread carrying a **full resolved agent**
— model, system, tools, skills, mcp_servers, version — not a reference.
That is the point of a roster: each member runs its own configuration, so
the snapshot is pinned per thread, exactly as `sessions.agent_snapshot`
is pinned per session.

`agent_name` is denormalised because every thread *event*
(`session.thread_created`, `session.thread_status_*`) carries it, while
the thread resource keeps it inside `agent.name`.

`stats` has a third field sessions don't have: `startup_seconds`.

### `events` — P0

Append-only, source of truth. The storage keys are ours; the wire type
projects a subset.

```sql
CREATE TABLE events (
    id            TEXT        PRIMARY KEY,           -- 'sevt_01abc'
    session_id    TEXT        NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    thread_id     TEXT        REFERENCES session_threads(id),  -- NULL = session scope
    type          TEXT        NOT NULL,
    payload       JSONB       NOT NULL DEFAULT '{}',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at  TIMESTAMPTZ,                       -- NULL = never happened; THE order
    UNIQUE (session_id, processed_at)
);
CREATE INDEX events_session_idx ON events (session_id, processed_at);
CREATE INDEX events_type_idx    ON events (session_id, type);
```

No `agent_id` column: the thread already names the agent, and an event
never carries one on the wire. No `seq` and no `turn_id` either — see
below.

**Tool pairing goes through event ids.** `agent.tool_result.tool_use_id`
is the id of the `agent.tool_use` **event**. Same for
`span.model_request_end.model_request_start_id` and
`user.tool_confirmation.tool_use_id`. Pairing is
`payload->>'tool_use_id' = events.id`, a self-join, no extra column.

`payload` for `user.message` / `agent.message` is `content` — blocks,
verbatim, in order.

**A NULL `processed_at` is not just "queued".** If a session terminates
before reaching an event, that event stays in the log unprocessed
forever — verified live. So `processed_at IS NULL` means *did not
happen*, and every projection filters it out rather than treating it as
pending.

**`thread_id` is nullable.** `session.status_*`, `session.usage` and
`user.message` carry no thread identity upstream; only
`session.thread_status_*` do. Attributing them to the primary thread
would invent a fact the platform never states.

### Ordering: `processed_at`, and nothing else

`processed_at` is a **sequence number wearing a timestamp**. Events
emitted together get consecutive single-microsecond increments:

```
…44.138466Z  agent.message
…44.138467Z  span.model_request_end
```

It holds across concurrent threads: in a live multiagent session where a
coordinator and its child interleave on one stream, sorting by
`processed_at` reproduced arrival order exactly (`REFERENCE.md` part two §2).

So there is no `seq` column. An earlier draft had one, per-thread, plus a
second per-session counter for NULL-thread events, plus a scope-dependent
sort. All of it was reimplementing what `processed_at` already does.

There is no `turn_id` either. A turn is real — it is the `running…idle`
stretch — but it has no **identity** worth handing out, and the evidence is
about its boundaries: two `user.message` events can fall inside one turn, and
a turn can contain zero model requests (`REFERENCE.md` part two §1). Nothing can be
grouped by it, so nothing needs to name it.

### `stop_reason` is an object### `stop_reason` is an object, not a string

The SDK makes `stop_reason` a discriminated union, which is why it is not
a `TEXT` column anywhere:

| variant | carries |
|---|---|
| `end_turn` | — |
| `requires_action` | **`event_ids[]`** — the events the agent is blocked on |
| `retries_exhausted` | retry status |
| `budget_reached` | — |

We emit one variant the reference has no equivalent for: **`max_steps_reached`**,
when `RUNAWAY_STEPS` trips. It is a backstop for a session with no budget
configured (ADR-0007), not a design limit, and it is deliberately set high
enough that reaching it means something is wrong. A consumer switching on
`stop_reason.type` will see a value the reference never sends.

`requires_action.event_ids` is load-bearing for the gate: it is where a
client finds the `tool_use_id` to answer with. And "resolving fewer than
all re-emits `session.status_idle` with the remainder," so it is a
worklist, not a flag.

## Endpoints

| Phase | Method | Path | Notes |
|---|---|---|---|
| P1 | POST | `/v1/agents` | response carries `version: 1` |
| P1 | GET/POST | `/v1/agents/{id}` | retrieve / update (`version` optional, 409 on mismatch) |
| P1 | GET | `/v1/agents/{id}/versions` | paginated history |
| P1 | POST | `/v1/agents/{id}/archive` | running sessions continue |
| P2 | POST | `/v1/sessions` | `agent`, `initial_events?`, `budget?` |
| P2 | GET/POST | `/v1/sessions/{id}` | update only `agent.tools`/`agent.mcp_servers`/`budget`; **must be idle** |
| P2 | GET | `/v1/sessions` | `agent_id` filter, paginated |
| P2 | POST | `/v1/sessions/{id}/archive` | must be idle |
| P2 | DELETE | `/v1/sessions/{id}` | must be idle; removes events and the sandbox |
| P4 | POST | `/v1/sessions/{id}/events` | **array**, applied in order; honours `Idempotency-Key` |
| P0 | GET | `/v1/sessions/{id}/events` | `types[]` filter, paginated |
| P0 | GET | `/v1/sessions/{id}/events/stream` | `event_deltas[]` opt-in |
| P3 | GET | `/v1/sessions/{id}/threads` | primary has `parent_thread_id: null` |
| P3 | GET | `/v1/sessions/{id}/threads/{thread_id}/stream` | **not** `/events/stream` |

Archive and delete require **idle**. To act on a running session, send
`user.interrupt` alone and wait — there is no force flag.

## Keys (admin only)

Anyone but the admin gets a 404 on all of these.

| | |
|---|---|
| `POST /v1/keys` | `{label, spend_cap_cents?}` -> 201 with the **secret in `key`, shown once**. The cap defaults to `PLATFORM_DEFAULT_CAP_CENTS` (100). |
| `POST /v1/keys` | `{email, label?, spend_cap_cents?}` -> 201 and **no secret**: that person signs in with Google. The email is stored lowercase; a second live invite for it is a 409. |
| `GET /v1/keys` | `id, label, email, spend_cap_cents, spent_cents, created_at, revoked_at`. Never a secret. |
| `POST /v1/keys/{id}` | `{label?, spend_cap_cents?}` -- change a cap without reissuing the key. |
| `POST /v1/keys/{id}/revoke` | The key stops working on the next request. |

A key sees only what it created. Anything else -- another person's agent or
session, by id, on any route -- is a 404. Past its cap, a key's next model request
is refused and the session stops with `budget_reached`; past `PLATFORM_MAX_RUNNING`
running sessions or `PLATFORM_MAX_SESSIONS_PER_HOUR` new ones, the request is a 429.
See ADR-0013.

### Sign-in (no token needed)

These three are outside `/v1`, because they are what you use before you have a
credential. See ADR-0014.

| | |
|---|---|
| `GET /auth/config` | `{google_client_id}` -- the public client id, or `null` if Google sign-in is not configured. |
| `POST /auth/google` | `{credential}`, the ID token from Google's button. 200 `{label, email}` and an `HttpOnly` `SameSite=Strict` cookie; 401 if Google rejects it or the address is unverified; **403 `{error:"not_invited", email}`** for a real account nobody invited; 404 if not configured; 502 if Google cannot be reached. |
| `POST /auth/logout` | Ends this login on the server and clears the cookie. |

`POST /auth/google` also returns `admin: true` for an address in `PLATFORM_ADMIN_EMAILS`.
That person is the admin for as long as the address stays on the list. `GET /v1/me`
(any caller) answers `{admin}` so a client knows what to show.

Past `PLATFORM_TOTAL_CAP_CENTS` across all guests, a model request is refused the same
way a per-person cap refuses it.

## Dry runs

### 1. Create an agent — P1

```
POST /v1/agents
{"name":"Coding Assistant","model":"claude-opus-5-5",
 "tools":[{"type":"agent_toolset_20260401"}],
 "system":"You are a helpful coding agent."}
```
```json
201
{"id":"agent_01HqR2k7vXbZ9mNpL3wYcT8f","type":"agent","name":"Coding Assistant",
 "model":{"id":"claude-opus-5-5","effort":{"type":"high"},"speed":"standard"},
 "system":"You are a helpful coding agent.","description":null,
 "tools":[{"type":"agent_toolset_20260401",
           "default_config":{"permission_policy":{"type":"always_allow"}}}],
 "skills":[],"mcp_servers":[],"multiagent":null,"metadata":{},
 "version":1,"created_at":"2026-09-23T10:02:11Z",
 "updated_at":"2026-09-23T10:02:11Z","archived_at":null}
```

The response **normalises**: a `model` string returns as an object with
`effort` and `speed` filled in; the toolset gains `default_config`. Store
what comes back.

### 2. Create a session, seeded — P2

```
POST /v1/sessions
{"agent":"agent_01HqR2k7vXbZ9mNpL3wYcT8f",
 "budget":{"type":"limit","max_list_cost":{"amount":"2500","currency":"USD"}},
 "initial_events":[{"type":"user.message",
   "content":[{"type":"text","text":"Add a /health route and run the tests."}]}]}
```
```json
201
{"id":"sesn_016DxggQ","type":"session","status":"running","title":null,
 "agent":{"id":"agent_01HqR2k7vXbZ9mNpL3wYcT8f","version":1,
          "model":{"id":"claude-opus-5-5","effort":{"type":"high"}},
          "system":"You are a helpful coding agent.",
          "tools":[{"type":"agent_toolset_20260401"}]},
 "sandbox_id":null,
 "usage":{"input_tokens":0,"output_tokens":0,
          "list_cost":{"amount":"0","currency":"USD"}},
 "stats":{"active_seconds":0.0,"duration_seconds":0.0},
 "budget":{"type":"limit","max_list_cost":{"amount":"2500","currency":"USD"}},
 "resources":[],"outcome_evaluations":[],"vault_ids":[],"deployment_id":null,
 "metadata":{},"created_at":"2026-09-23T10:04:53Z","archived_at":null}
```

Non-empty `initial_events` starts the loop in the same call — status is
**running**. The seeded events are **not echoed**; read them back from
the event list. Only `user.message` and `user.define_outcome` are
accepted there, max 50, validation all-or-nothing.

### 3. Send events — P4

```
POST /v1/sessions/sesn_016DxggQ/events
{"events":[{"type":"user.interrupt"},
           {"type":"user.message",
            "content":[{"type":"text","text":"Instead, fix the bug on line 42."}]}]}
```
```json
202
{"data":[{"id":"sevt_01k2","type":"user.interrupt","processed_at":null},
         {"id":"sevt_01k3","type":"user.message","processed_at":null}]}
```

An array, applied in order — interrupt-then-redirect is one call.
`processed_at` stays null until applied. A model response in flight stops
immediately; a running tool call delays it and the session stays
`running` until it lands.

`user.interrupt` takes an optional `session_thread_id`: **absent means
interrupt every non-archived thread** in a multiagent session, present
means only that thread. The interrupted turn ends with
`stop_reason: {"type":"end_turn"}` — the same value as a clean finish.

### 4. A real turn — P0

Not invented: this is the event sequence of a live session
(`sesn_016DxggQ…`, a web-search agent), read back with
`ant beta:sessions:events list`.

```
 0  session.status_running          {}
 1  session.thread_status_running   {agent_name, session_thread_id}
 2  user.message                    {content:[{type:"text",text:"what is the weather in bengaluru"}]}
 3  span.model_request_start        {}
 4  agent.thinking                  {}
 5  span.model_request_end          {is_error, model_request_start_id, model_usage}
 6  agent.tool_use                  {name:"web_search", input:{query}, evaluated_permission, evaluation}
 7  agent.tool_result               {tool_use_id, is_error, content:[…search_result blocks…]}
 8  span.model_request_start        {}
 9  agent.message                   {content}
10  span.model_request_end          {…}
11  session.thread_status_idle      {agent_name, session_thread_id, stop_reason:{type:"end_turn"}}
12  session.usage                   {usage, budget}
13  session.status_idle             {stop_reason:{type:"end_turn"}}
```

Five things this changes:

- **There is no turn.** The status events come first and the user message
  is event 2, so `user.message` → idle loses its own opening — but
  `running` → `idle` is not a turn either. A later probe put **two**
  `user.message` events inside one such period, and produced a period
  with zero model requests. `REFERENCE.md` part two §1 has the traces. Nothing in
  this schema groups by turn.
- **Tool events are siblings of model-request spans, not children.**
  `agent.tool_use` / `agent.tool_result` land *between* one
  `span.model_request_end` and the next `span.model_request_start`. A
  fold that nests tool calls inside the model call that requested them is
  inventing a tree the log does not have.
- **Content events are not reliably inside the span either.** In one
  turn `agent.message` arrives 1µs *before* `span.model_request_end`; in
  another, 430ms *after* it. Close spans on the span events alone.
- **Parallel tool calls appear as runs**: `tool_use, tool_use,
  tool_result, tool_result` — not interleaved pairs. Pair by
  `tool_use_id`, never by adjacency.
- **`agent.thinking` has no payload at all** — no keys beyond `id`,
  `type`, `processed_at`. It is a progress signal, exactly as documented.

#### `processed_at` is an ordering key wearing a timestamp

The live data is why there is no `seq` column:

```
 9  …44.138466Z  agent.message
10  …44.138467Z  span.model_request_end
34  …42.803987Z  agent.message
35  …42.803988Z  agent.tool_use
36  …42.803989Z  agent.tool_use
```

Consecutive **single-microsecond** increments. The platform is
synthesising order into `processed_at` for events emitted together — it
is a sequence number in timestamp clothing, which is why listing orders
by it. It holds across concurrent threads too (`REFERENCE.md` part two §2), so a
column of our own would only reimplement it.

#### Field shapes, exactly

```json
"evaluation": {"type": "auto", "evaluated_permission": {"type": "allow"}}
```
`evaluated_permission` appears **twice**: a bare string on the event, and
an object nested inside `evaluation`, which also names the policy that
decided (`auto`). Store `evaluation` whole; do not flatten it.

```json
"model_usage": {"input_tokens":10, "output_tokens":131,
                "cache_read_input_tokens":5127, "cache_creation_input_tokens":351}
```
```json
"usage": {"input_tokens":17, "output_tokens":190, "cache_read_input_tokens":10717,
          "cache_creation": {"ephemeral_5m_input_tokens":4826, "ephemeral_1h_input_tokens":0},
          "list_cost": {"amount":"2","currency":"USD"},
          "server_tool_use": {"web_search_requests":1, "web_fetch_requests":0},
          "active_seconds": 4.843}
```
**Cache creation is spelled two different ways.** Flat
`cache_creation_input_tokens` on a model request; nested `cache_creation`
broken down by cache lifetime on the session. Same concept, two shapes —
a summer that assumes one will silently miss the other.

`session.usage` fires **once per thread idle** — not per session idle,
and not per turn. In a multiagent session it appears after a child
thread goes idle with no session-level idle nearby (`REFERENCE.md` part two §6).
It carries cumulative totals plus an echo of the budget.

### 5. A gated turn — built, see `docs/adr/0009`

```
event: agent.tool_use
data: {"id":"sevt_01q1","type":"agent.tool_use","name":"bash",
       "input":{"command":"git push"},"evaluated_permission":"ask",
       "evaluation":{"type":"always_ask"}}

event: session.status_idle
data: {"id":"sevt_01q2","type":"session.status_idle",
       "stop_reason":{"type":"requires_action","event_ids":["sevt_01q1"]}}
```

The client answers by id:

```
POST /v1/sessions/sesn_016DxggQ/events
{"events":[{"type":"user.tool_confirmation",
            "tool_use_id":"sevt_01q1","result":"deny",
            "deny_message":"Don't push; open a PR instead."}]}
```

`deny_message` is only allowed when `result` is `deny`. Answering fewer
than all of `event_ids` re-emits `session.status_idle` with the
remainder — so a gate is a worklist, and the reader must treat it as one.

### 6. Delegation — P5

```
event: session.thread_created
data: {"id":"sevt_01p0","type":"session.thread_created",
       "session_thread_id":"sthr_1a4","agent_name":"reviewer"}

event: agent.thread_message_received
data: {"id":"sevt_01p2","type":"agent.thread_message_received",
       "from_agent_name":"reviewer",
       "content":[{"type":"text","text":"Missing a 503 path when the DB is down."}]}

event: session.thread_status_idle
data: {"id":"sevt_01p3","type":"session.thread_status_idle",
       "session_thread_id":"sthr_1a4","agent_name":"reviewer",
       "stop_reason":{"type":"end_turn"}}
```

Child lifecycle is cross-posted to the primary stream; the child's own
tool events are not — read `/threads/sthr_1a4/stream` for those. A
cross-posted event is recognisable precisely because `session_thread_id`
is **set**; on a thread's own events it is empty.

## Deviations from the platform

Two, both forced by being a database rather than a stream:

1. **Storage keys on rows.** `session_id` / `thread_id` are columns here
   and absent from the wire type. Not a disagreement — a row needs a
   partition key; a streamed event gets its context from the connection.
2. **No `environments` resource.** Upstream it is reusable sandbox config
   (packages, networking, cloud vs self-hosted). We run one template, so
   the config has nothing to vary. The *semantics* are unchanged — a
   sandbox belongs to one session and is never shared — the resource is
   collapsed into `sessions.sandbox_id`. Reversible: every session
   backfills to a single default environment.

Earlier drafts also deviated with `seq` and `turn_id`. Both were removed
after `REFERENCE.md` showed the platform needs neither, and that one of
them encoded a concept ("turn") that does not exist.

**Not building:** permission policies beyond one gate, MCP connector,
skills, vaults, memory stores, webhooks, scheduled deployments and
deployment runs, files, outcome evaluation, advisors, self-hosted
environments, dreams. Columns absent, not stubbed.

## Pagination, as built

Every list endpoint takes `limit`, `order` and `after`, and returns the same
envelope:

```json
{"data": [...], "next_page": "page_eyJvIjoi…", "prev_page": null,
 "has_more": true}
```

- **Keyset, not OFFSET**, on `(created_at, id)` — or `(processed_at, id)` for
  events. Ids are random uuids, so the timestamp alone is not a total order;
  a tie straddling a page boundary drops or repeats the tied rows. `tests/
  test_pagination.py::test_a_tie_on_created_at_loses_nobody` forces the tie.
- **Cursors carry their order.** Reusing a `desc` cursor under `order=asc` is a
  400, because the alternative is a page that overlaps the previous one.
- **`limit` is clamped, not rejected** (max 200). `limit=0` or a non-integer is
  a 400.
- **Events exclude unprocessed rows.** `processed_at: null` means never
  happened, so there is no position for a cursor to point at.

Two named divergences from the reference:

- **`prev_page` is always null.** Backward paging needs the query run in the
  inverted order and nothing consumes it yet.
- The no-op-update and 409 semantics below are **reasoned from this document,
  not observed against the live API** — `ANTHROPIC_API_KEY` was unavailable
  when they were built. They are the first thing to re-check.

### `POST /v1/agents/{id}`

Mints a new version only when `model`, `system`, `description`, `tools` or
`metadata` actually differ from the current version. `name` lives on the agent
row and never mints one. `version`, if sent, is a precondition: a mismatch is
`409` with `current_version` in the body.
