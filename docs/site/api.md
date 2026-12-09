# API reference

A JSON API over HTTPS. Base URL: `https://agents.harshakiran.com/v1`.

## Basics

**Authentication.** `GET` requests need no credential. Writes need an `Authorization: Bearer <key>` header, with a key issued by the admin, or the login cookie that Google sign-in sets in the browser. There is no self-serve key yet. See [Access and limits](access.md#signing-in).

**Ids** are prefixed: `agent_`, `sesn_`, `sthr_` (thread), `sevt_` (event).

**Money** is integer cents as a string, with a currency: `{"amount": "250", "currency": "USD"}`.

**Pagination.** Lists return a page and a cursor:

```json
{ "data": [ … ], "next_page": "page_eyJvIjoi…", "prev_page": null, "has_more": true }
```

Pass `after=<next_page>` for the next page. `limit` defaults to 50 (20 for an agent's versions, 100 for events) and is capped at 200. `order` is `desc` (newest first), except for events, which are `asc`.

## Agents

### POST /v1/agents

Create an agent. Returns `201` and the agent at version 1.

| field | type | description |
|---|---|---|
| `name` | string | **Required.** |
| `model` | string or object | An OpenRouter model id, or `{"id", "max_tokens"}`. |
| `system` | string | The system prompt. |
| `description` | string | |
| `tools` | array | `"write_file"`, `"edit_file"`. `bash` is always included. |
| `permissions` | object | Tool name or `"*"` to `auto`, `always_ask` or `always_deny`. |
| `sandbox` | object | Lifecycle and preview settings. See [Sandboxes](sandboxes.md). |
| `visibility` | string | `public` (default) or `private`. |
| `metadata` | object | String values only. |

### GET /v1/agents

List agents you can see, newest first. `include_archived=true` to include archived ones.

### GET /v1/agents/{id}

Get an agent at its current version, or an older one with `?version=N`.

### POST /v1/agents/{id}

Update an agent. Send only the fields to change. A change to its configuration creates a new version; `name` and `visibility` do not. Send `version` to fail with `409` if someone else updated it first.

### GET /v1/agents/{id}/versions

List an agent's versions.

### POST /v1/agents/{id}/archive

Archive an agent. Its existing sessions keep running.

## Sessions

### POST /v1/sessions

Start a session. Returns `201`.

| field | type | description |
|---|---|---|
| `agent` | string or object | **Required.** An agent id, or `{"id", "version"}` to pin a version, or `{"type": "agent_with_overrides", "id", "model"?, "system"?, "tools"?}`. |
| `initial_events` | array | `user.message` events. The session starts running immediately. |
| `budget` | object | `{"type": "limit", "max_list_cost": {"amount", "currency"}}`. |
| `title` | string | |

### GET /v1/sessions

List sessions you can see, newest first, archived ones included. Filter with `agent_id` and `status`.

### GET /v1/sessions/{id}

Get a session, with its `status`, `usage` and the `agent_snapshot` it runs.

### POST /v1/sessions/{id}

Change a session's `title` or `budget`. The budget can only change while it is idle.

### POST /v1/sessions/{id}/archive

Make a session read-only. Idle sessions only.

### DELETE /v1/sessions/{id}

Delete a session, its events and its files. Idle sessions only.

### GET /v1/sessions/{id}/preview

For an agent with a `session` lifecycle and a `port`: the URL its app is served at.

```json
{ "url": "https://3000-i8k2….e2b.app", "port": 3000 }
```

`url` is `null`, with a `reason`, before the first tool call or after the box has stopped. `404` if the agent serves nothing.

### GET /v1/sessions/{id}/threads

The session's threads. Every session has one today.

## Events

### POST /v1/sessions/{id}/events

Send events. Returns `202` once they are queued. Applied in order.

```json
{ "events": [
  { "type": "user.interrupt" },
  { "type": "user.message", "content": [{ "type": "text", "text": "Stop. Use the CSV instead." }] }
] }
```

Send an `Idempotency-Key` header to make retries safe. See [Events and streaming](events.md) for every type.

### GET /v1/sessions/{id}/events

The event log, oldest first. Filter with `types`, repeated.

### GET /v1/sessions/{id}/events/stream

The event log as Server-Sent Events, live. Resume with `Last-Event-ID`.

### GET /v1/sessions/{id}/transcript

The log shaped for display: grouped by speaker, with queued messages and interrupts marked.

## Versions

For agents with `sandbox.save`. See [Sandboxes](sandboxes.md#versions).

### GET /v1/sessions/{id}/checkpoints

List saved versions, newest first.

### GET /v1/sessions/{id}/checkpoints/{seq}/download

Download a version as `.tar.gz`.

### POST /v1/sessions/{id}/checkpoints/{seq}/restore

Restore a version into the running box. `409` if a turn is running or the box has stopped.

### GET /v1/sessions/{id}/workspace

The newest version as `.tar.gz`.

## Account

### GET /v1/me

Who you are: `{"id", "admin"}`. `401` when signed out.

### POST /auth/logout

End this browser's login.
