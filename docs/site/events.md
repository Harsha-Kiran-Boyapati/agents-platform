# Events and streaming

A session's event log is the only thing the platform stores about it. The transcript, the cost and the session's status are all computed from it. Read it as a list, or tail it live.

## The event shape

Every event is flat: an `id`, a `type`, a `processed_at`, and the fields of that type.

```json
{
  "id": "sevt_01JQ8ZD4K1",
  "type": "agent.tool_use",
  "processed_at": "2026-12-08T10:04:53.138466Z",
  "name": "bash",
  "input": { "command": "ls -la" }
}
```

`processed_at` is the event's position in the session. Events emitted in the same instant are a microsecond apart, so it is a strict order: sort by it, and by nothing else.

## Queued and processed

An event you send is stored with `processed_at: null`. That means **it has not happened yet**: the agent has not seen it. It gets a position when the session applies it, at the start of the next turn or straight away if the session is idle.

So a `202` from `POST /events` means *accepted*, not *done*. Unprocessed events never appear in the event list or the stream.

## Event types

### Sent by you

| type | fields | effect |
|---|---|---|
| `user.message` | `content`: text blocks | Starts a turn, or queues behind the current one. |
| `user.interrupt` | — | Stops the current turn. Anything sent after it in the same call runs next. |
| `user.tool_confirmation` | `tool_use_id`, `result` (`approve`/`deny`), `deny_message?` | Answers a call waiting for approval. |

### Emitted by the agent

| type | what happened |
|---|---|
| `agent.message` | The model said something. `content` holds text blocks. |
| `agent.tool_use` | The model asked to run a tool. `name`, `input`. |
| `agent.tool_result` | A tool finished. `tool_use_id`, `is_error`, `content`. |
| `agent.tool_result_cleared` | An old tool result was cleared to save context. |
| `agent.thread_context_compacted` | Earlier events were summarised to save context. |

Tool calls in one step run in parallel, so results arrive in runs, not interleaved pairs. **Pair results with calls by `tool_use_id`, never by position.**

### Emitted by the platform

| type | what happened |
|---|---|
| `session.status_running` / `session.status_idle` | A turn started or ended. `status_idle` carries the `stop_reason`. |
| `session.thread_status_running` / `_idle` | The same, per thread. |
| `span.model_request_start` / `_end` | A model request. The end carries token counts and cost. |
| `session.usage` | Running totals for the session, after each turn. |
| `session.status_rescheduled` | The model provider failed transiently; the request is being retried. |
| `session.error` | Something failed that the agent cannot recover from. Followed by `session.status_terminated`. |
| `session.updated` | The title, budget or archive state changed. |

## Streaming

```bash
curl -N $PLATFORM/v1/sessions/sesn_…/events/stream
```

The stream sends every processed event as it is appended. Each Server-Sent Event's `event:` is the event type and its `id:` is the event's `processed_at`.

The server closes the stream a couple of seconds after the session goes quiet. Reconnect with the last `id` you received, in a `Last-Event-ID` header or an `?after=` parameter, and the stream resumes from there instead of replaying the log. Browsers' `EventSource` does this for you.

```js
const es = new EventSource(`/v1/sessions/${id}/events/stream`, { withCredentials: true });
es.addEventListener("agent.message", (e) => render(JSON.parse(e.data)));
es.addEventListener("session.status_idle", (e) => done(JSON.parse(e.data).stop_reason));
```

## Listing

`GET /v1/sessions/{id}/events` returns the log in pages, **oldest first** (unlike every other list). Filter with `types`, repeated for more than one:

```bash
curl "$PLATFORM/v1/sessions/sesn_…/events?types=agent.message&types=agent.tool_use&limit=50"
```

`GET /v1/sessions/{id}/transcript` returns the same log shaped for people: grouped by speaker, with queued messages and interrupts marked.

## Retries without duplicates

Send an `Idempotency-Key` header with `POST /events`. A retried request with the same key queues nothing new, so you can retry a timed-out send safely.

```bash
curl $PLATFORM/v1/sessions/sesn_…/events \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: 7c1e9a52-msg-4" \
  -H "Content-Type: application/json" \
  -d '{"events":[{"type":"user.message","content":[{"type":"text","text":"Continue."}]}]}'
```
