# How it works

The platform is a small set of ideas held strictly: the log is the only store, a turn is a durable workflow, and the sandbox is disposable.

## Three decisions

**The log is the only store.** The transcript, the cost and the model's input are computed from a session's events, never stored beside them. A few values, such as status, are cached for speed; when one disagrees with the log, the log is right. ([ADR-0001](../adr/0001-the-log-is-the-only-store.md))

**A turn is a Temporal workflow.** Retries, crash recovery and "one turn per session at a time" are the workflow engine's job. A worker can die mid-turn and another finishes it. ([ADR-0003](../adr/0003-temporal-owns-exclusivity.md))

**The sandbox is disposable.** What a session keeps is its files, never a machine. A box can be lost at any time and the session carries on. ([ADR-0011](../adr/0011-a-sandbox-is-not-a-resource.md), [ADR-0015](../adr/0015-a-sandbox-lifecycle-is-chosen-per-agent.md))

## The system

```text
   browser / API client
           │ HTTPS
       ┌───▼───┐
       │ Caddy │  TLS
       └───┬───┘
       ┌───▼────┐   start or signal   ┌──────────┐
       │  API   │────────────────────▶│ Temporal │  durable workflow state
       │ REST + │                     └────┬─────┘
       │  SSE   │                          │
       └───┬────┘                     ┌────▼─────┐    HTTPS   ┌────────────┐
           │ SQL                      │  Worker  │───────────▶│ OpenRouter │  models
       ┌───▼──────┐◀──── SQL ─────────│ the turn │            └────────────┘
       │ Postgres │                   │   loop   │    HTTPS   ┌────────────┐
       └──────────┘                   └──────────┘───────────▶│    E2B     │  sandboxes
                                                              └────────────┘
```

| component | role |
|---|---|
| **API** | REST under `/v1`, the event stream, the web app and these docs. Starts no background jobs. |
| **Worker** | Runs every turn: model calls, tool calls, snapshots. |
| **Temporal** | Remembers where each turn is, so a crash resumes instead of restarting. |
| **Postgres** | The event log and every table. |
| **OpenRouter** | The model provider, and the source of every cost figure. |
| **E2B** | The sandboxes agents' commands run in. |

## A message, end to end

```text
 client          API                         worker                        outside
   │ POST /events
   ├────────────▶ check access and limits
   │              store event (queued)
   │ ◀── 202 ───  ring the session's workflow
   │                                         open the turn
   │                                         apply queued input, in order
   │                                         ┌─ each step ──────────────────────┐
   │                                         │ check the permission gate        │
   │                                         │ compact context if needed        │
   │                                         │ call the model ──────────────────┼──▶ OpenRouter
   │                                         │ run tool calls, in parallel ─────┼──▶ E2B
   │                                         └──────────────────────────────────┘
   │                                         snapshot the files
   │ ◀── SSE: each event as it is written ── close the turn: idle + usage
```

1. **Accept.** The API checks who you are and your limits, stores the event as queued and answers `202`. The event is durable before anything runs.
2. **Ring.** The API signals the session's workflow, starting it if none is running. The workflow id is the thread id, so two turns can never run at once on one thread.
3. **Run.** The worker applies queued input and steps until the model stops calling tools, a budget runs out, or an interrupt arrives.
4. **Hand over.** Before finishing, the workflow checks the log for input that arrived meanwhile. If there is some, it starts the next turn immediately.

## Failure and recovery

Every model-provider failure falls into one of four classes, decided in one place.

| class | cause | what happens |
|---|---|---|
| Unavailable | Timeouts, `429`, `5xx` | Retried, up to three attempts. You see `session.status_rescheduled`. |
| Context overflow | The input is too long | Compact and retry, up to twice. |
| Rejected | Any other `4xx` | The session ends with `session.error`. |
| Provider error | Our key, credit or model id is wrong | The session ends, marked as the platform's fault, not yours. |

**A worker dies mid-turn.** Temporal hands the turn to another worker. A tool call left without a result is answered with an error, not re-run, because it may already have had its effect; the agent decides whether to retry. A model request that was answered but not yet recorded is not paid for twice: each request carries a key, and the logged answer is reused.

**A tool fails.** Tools get exactly one attempt. The failure is returned to the agent as a result it can read, never retried behind its back.

## Cost accounting

Each model request records the cost the provider reported for it. There is no rate table to drift out of date. Totals are summed exactly in decimal and rounded up to the cent, once. Budgets and account caps are checked before each request, which is what makes them limits rather than reports. ([ADR-0004](../adr/0004-the-provider-prices-the-tokens.md))

## Known limits

- **One thread per session.** The data model supports multi-agent sessions; nothing starts one yet.
- **Files only arrive by the agent writing them.** There is no upload API, and nothing is shared between sessions.
- **Commands are limited to 30 seconds**, and tool results to 64 KiB.
- **A lost snapshot is silent.** The next turn starts with no files, and the log does not say why.
- **Kept boxes are not reaped yet.** A `session` box that is never visited again stays paused until its session is deleted.
- **Backups live on the same machine** as the database.
