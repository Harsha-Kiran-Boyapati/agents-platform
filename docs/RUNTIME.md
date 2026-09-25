# 06-platform — failure, resume, compaction, traces

Four questions that look separate and are not. Each is answered by the
same fact: **the log is the state.** Recovery replays it, compaction
folds it, traces project it.

## 1. The server dies mid-turn

A session is `running`. The harness has emitted
`span.model_request_start` and is waiting on the model. The process is
killed.

Nothing is running, but `sessions.status` still says `running`. That is a
**zombie**: no worker owns it, nobody will advance it, and a client
streaming it waits forever. Three things are needed — ownership,
detection, repair.

### Ownership: the workflow id

> **Superseded.** We built a lease first — `lease_owner` / `lease_expires`,
> a heartbeat thread, fencing on every write, and a sweeper hunting
> expired ones. It produced three bugs in as many weeks: a tool outliving
> its lease and running twice, two workers interleaving events in one log,
> and a heartbeat that renewed a lease which had already expired. That
> trajectory is why we moved to Temporal (`TEMPORAL.md`).

A period is a `ThreadTurn` workflow with `workflow_id = thread_id`.
Temporal runs at most one workflow per id, so "one period per thread at a
time" is a property of the id rather than of a column, a clock and a
fencing check. There is nothing to claim, nothing to renew, and nothing
to reclaim.

What survives from the lease era is its *trick*. The session's status is
derived — `running` while any thread is — so both transitions are
conditional UPDATEs, or two threads arriving (or leaving) in the same
microsecond would both emit the event:

```sql
UPDATE sessions SET status = 'idle'
WHERE id = $sid AND status = 'running'
  AND NOT EXISTS (SELECT 1 FROM session_threads
                  WHERE session_id = $sid AND status = 'running' AND id <> $tid)
RETURNING id;          -- no row = someone else is still working
```

### Detection: the cluster

A worker that dies loses nothing. The workflow's history is in the
cluster, another worker picks it up, and an activity that was in flight
is retried under its policy. The sweeper that used to poll for expired
leases is gone.

Two things it also did survive, in different places:

- **`session.status_rescheduled`** — the reference's word for "transient
  error, retrying automatically." Temporal retries *inside* the activity,
  where the workflow cannot see it, so `call_model` emits the event
  itself when it is handed a second attempt. Without that the log would
  quietly lose the signal.
- **Closing dangling tool calls** — now the `close_dangling` activity,
  which every period runs before it steps.

### Repair: close what dangles

Replay is conceptually free because `step(events)` is stateless. Two
things in the log can be half-finished, and they are not equally
dangerous.

**A dangling span is harmless.** `span.model_request_start` with no
`_end` never reaches the model, because spans are observability and
`to_messages()` ignores them. The trace shows an unclosed span, which is
exactly the truth. This is a dividend of keeping tool calls *out* of
spans: the observability layer can be ragged without corrupting state.

**A dangling `agent.tool_use` is the real failure.** The model asked for
`bash`, the tool ran — with side effects in the sandbox — and the process
died before `agent.tool_result` was written. Now:

- `to_messages()` produces an unanswered `tool_use` block, which is an
  **invalid request**. The session cannot take another turn.
- Re-running the tool may apply the side effect twice.

So recovery closes it, before anything else:

```python
for e in unanswered_tool_uses(events):
    log.append(session_id, "agent.tool_result", tool_use_id=e.id,
               is_error=True,
               content=[{"type":"text","text":"interrupted: worker restarted"}])
```

At-most-once, not at-least-once. The agent sees a failed tool and decides
whether to retry, which is a judgement it is better at than we are — and
a wrong retry is visible in the log rather than silent.

**The platform does exactly this.** A denied tool call comes back as a
normal `agent.tool_result` with `is_error: true` and a readable
explanation — not as a hole in the transcript (`REFERENCE.md` part two §3). So a
synthetic error result is the house style, not a workaround. `04-memory`
already calls pair integrity a storage invariant, and
`utils/openai_format.close_dangling()` is the same idea on transcripts.

**Order matters:** close dangling pairs, emit `session.status_rescheduled`,
*then* call `step()`. A `step()` on an unclosed log builds an invalid
request and fails in a way that looks like a model error.

### The sandbox may not have survived

`sessions.sandbox_id` lets a worker reconnect to a live box, the way
`05-project`'s `resume_workspace(sandbox_id)` does. But a sandbox has its
own idle timeout and can die independently of us.

With volumes deliberately out of scope, **a dead sandbox means the
session's files are gone** while its conversation survives — the agent
will confidently reference files that no longer exist. That is the real
price of the no-volumes decision, and it is worth saying out loud rather
than discovering it.

Minimum honest handling: on reconnect failure, emit `session.error` and
terminate the session rather than silently starting a fresh empty box
under a conversation that assumes otherwise.

## 2. Continuing a session

There is no resume path, because resume is the only path. Every turn —
the first, the fifth, the one after a crash, the one after a gate
approval — is the same call:

```
read the log → project to messages → step() → step() → … → idle
```

Three cases that look different and are not:

| | what is in the log | what changes |
|---|---|---|
| next message | a settled log | nothing |
| a steering message mid-run | an extra `user.message`, no boundary | nothing — it is queued and applied at the next safe point |
| after a crash | a dangling `tool_use` | recovery closes it first |
| after a gate | `requires_action` + a confirmation | the confirmation is just another event |

That uniformity is the entire return on the events-as-source-of-truth
decision. If any of these needed its own code path, the decision would
not have paid.

## 3. Compaction

When the projected message array outgrows the context window, something
has to give. The question that matters is **whether compaction rewrites
the log or appends to it.**

It appends. The log is immutable, so compaction is an event:

```json
{"type": "agent.thread_context_compacted",
 "through_event_id": "sevt_01KhUQ…",
 "content": [{"type":"text","text":"<summary of everything up to there>"}]}
```

`to_messages()` then reads: everything at or before `through_event_id`
collapses into the summary block; everything after replays verbatim. The
projection changes; the history does not.

Two consequences worth having on purpose:

- **Compaction is auditable and reversible.** The dropped turns are still
  in the table. You can replay the full log to see exactly what the agent
  stopped being able to remember — the usual "why did it forget that"
  question becomes a query. A system that compacts by rewriting its state
  destroys the evidence at the moment it becomes interesting.
- **Compaction is a thread-level event**, because a context window is a
  thread. A coordinator can compact while a child thread doesn't.

The summary itself is a model call and should be traced like one: its own
`span.model_request_start` / `_end`, so its cost appears in
`session.usage` rather than vanishing into overhead.

Not in P1 — but the event exists in the vocabulary now, so the log can
record it the day it ships without a schema change.

## 4. Traces

A trace is **not a second system**. It is the second projection, beside
`to_messages()`:

```python
to_messages(events) -> list[Message]   # what the model sees
to_trace(events)    -> Trace           # what an operator sees
```

Both read `ORDER BY processed_at`, both are pure, both are testable against
recorded logs. `to_trace` defines its own trace shape rather than
importing `harness.trace.Trace` from the repo root — this module imports
nothing from outside itself. An adapter for `03-evals` belongs in
`03-evals`, reading these events, so the dependency points inward.

What it has to synthesise, because the platform's vocabulary does not
carry it:

- **Tool spans.** Tool calls are not spans upstream. Pair
  `agent.tool_use` to `agent.tool_result` on `tool_use_id` and build a
  span, with duration from the two `processed_at` values.
- **Sibling structure, not nesting.** Verified against a live session:
  tool events land *between* model-request spans, and `agent.message`
  falls on either side of a span close. Do not build a tree the log does
  not contain.
- **Unclosed spans stay unclosed.** A crash leaves a dangling
  `model_request_start`; the trace should show it that way, since that is
  the fact an operator is looking for.

The reader folds a session and prints the span tree. Not a turn — there
is no turn (`REFERENCE.md` part two §1).
The table also answers what no trace viewer does, in SQL — which tools
get called, what they cost, how often a gate is denied.

Later, if it earns it: `to_otel(events)` is a third projection, and the
same purity argument applies. Not now.

## Built

All of the above is implemented and tested offline (`tests/test_platform.py`):

- **Exclusivity**, as `workflow_id = thread_id`. No lease, no heartbeat, no
  fencing. (The lease and its `_Heartbeat` existed and are deleted; see above
  for why.)
- **Recovery**, as the cluster plus one activity: `close_dangling` answers every
  unanswered `agent.tool_use` at-most-once before a period steps.
- **Model retries**, in `worker.drive` — not in `step()`, which makes one
  model request and raises. Each of the four `client` errors gets a different
  answer: `ModelUnavailable` backs off and steps again, `ContextOverflow`
  compacts and steps again, `ModelRejected` and `ProviderError` are terminal
  and differ only in who the message is for. The wait honours the provider's
  `Retry-After`, is jittered so concurrent sessions do not march in step, and
  polls rather than blocking so a cancel is not swallowed for as long as the
  provider asked for. Retrying is visible as `session.status_rescheduled`
  rather than hidden; exhausting attempts ends the session with
  `retry_status: exhausted`. A timeout gets one attempt fewer, because it was
  probably billed in full and retrying pays for the same tokens again — the
  rescheduled event carries `maybe_charged` so that waste is countable.
  Because retry lives above `step()`, **each attempt is its own span**; the
  previous shape recorded N billed requests as one, so every attempt but the
  winner was paid for and never written down. See `TEMPORAL.md`.
- **Interrupts.** A queued `user.interrupt` is *not* applied with the rest of
  the input — applying it up front consumed it before the loop could see it,
  merging the follow-up into the same period. It stays queued until the loop
  reaches a safe point, then ends that period with `end_turn` (no
  interrupt-specific reason, as the reference does) and the follow-up starts
  the next period. `drive_and_drain` does interrupt-then-redirect in one call.
- **A vanished sandbox** terminates the session with
  `error.type: sandbox_unavailable` instead of silently starting an empty box
  under a history that assumes otherwise.

One bug worth recording: that sandbox path originally `return`ed from inside
the `try`, so the `finally` ran its normal-completion branch and reset the
status to `idle` moments after setting it to `terminated`. The check now sits
above the `try`.

## What this adds to the phases

- **P1** — exclusivity. Correctness, not operations (a lease at first; now the workflow id).
- **P3** — the sweeper, dangling-pair recovery, `session.status_rescheduled`,
  sandbox-reconnect failure as `session.error`.
- **P7** — `to_trace` and the reader.
- **Unscheduled** — compaction, now built: tiered (clear old tool results
  first, summarise only if that is not enough), append-only, with a cut that
  cannot orphan a tool result. Triggered by `worker.drive`, never by `step()`,
  so its cost lands in `session.usage` like any other request.
- **Not built** — metering. Note for whoever does it: session runtime must be
  measured on `events.created_at`, never `processed_at`. That column is a
  sequence number wearing a timestamp — under a burst it advances a microsecond
  per event regardless of elapsed time — and it looks enough like a clock that
  someone will bill on it.
