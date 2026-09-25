# The turn as a workflow

How orchestration works: what is an activity, what is workflow code, how
threads become child workflows, and which timeouts bound what. Written as a
plan before the move and kept as the description afterwards, so anything
phrased as intention below has since happened — `docs/adr/0003` is the decision
itself, and this is the mechanism.

## Why

Not a feature comparison. The lease has produced three bugs — double
execution, two workers interleaving, and a heartbeat that renews an
already-expired lease — and the list of things still unbuilt is dispatch,
deadlines, and a session lifetime cap. That is a trajectory, and its
usual endpoint is Temporal.

Orchestration is **not our product**. The event log, the agent
vocabulary, the projections, the gate and the compaction boundary are.
Nobody here wants to be an expert in distributed locking, which is
exactly the condition under which teams migrate.

And the cheapest moment to adopt is before there is history to migrate.
Deleting 200 lines now is cheap; migrating live sessions off 2,000 lines
in a year is not.

`workflow_id = session_id` gives exactly-one-runner for free. That single
property replaces the entire lease apparatus.

## The rule that makes it safe

> **Every activity is idempotent *given the log*.**

This is the whole design. Temporal retries activities at least once: an
activity can succeed, the worker can die before reporting completion, and
the activity runs again. For `call_model` that means a second billed
request; for `run_tool` it means running `rm -rf` twice.

So every activity that has a side effect first asks the log whether it
already happened, keyed by the `idempotency_key` the workflow passes
(Temporal's stable `activity_id`, passed explicitly so activities stay
plain functions we can test without a server):

```python
prior = log.find_span(session_id, idempotency_key)
if prior: return descriptor_from(prior)     # already done; do not call again
```

`run_tool` needs no new machinery for this — an `agent.tool_result`
already exists for its `tool_use_event_id`, or it does not. That is the
same predicate `unanswered_tool_uses()` uses today.

## The second rule

> **Activities return descriptors, not payloads.**

Activity results are stored in workflow history. Returning a full model
reply would put the conversation in two places. Activities write content
to the log and return ids and small facts.

History then records *what we decided*; the log records *what happened*.
They cannot meaningfully disagree, because the log wins by construction —
which is what keeps this from being the dual-state problem we rejected
Redis over.

## The third rule

> **Signals are doorbells, not letters.**

`input_arrived(kind)` carries no payload. The API writes the event to
Postgres — durable, acknowledged, 202 — and then rings the bell. If the
signal is lost, nothing is lost: the event is in the table and a backstop
sweep finds it.

A signal carrying the message would be a dual write, with one ordering
that strands the message and another that loses it.

## Types

```python
@dataclass
class TurnInput:
    session_id: str
    thread_id: str

@dataclass
class SessionSnapshot:          # everything the workflow needs to decide with
    agent: dict                 # the resolved agent snapshot
    context_window: int
    sandbox_alive: bool
    budget: dict | None

@dataclass
class CallModelInput:
    session_id: str
    thread_id: str
    idempotency_key: str

@dataclass
class ModelCallResult:
    stop_reason: str            # end_turn | tool_use | max_tokens
    tool_use_event_ids: list[str]
    input_tokens: int           # the workflow's compaction trigger, kept in
    output_tokens: int          # workflow state so deciding costs no round trip
    model: str                  # which model ACTUALLY answered
    span_event_id: str

@dataclass
class RunToolInput:
    session_id: str
    thread_id: str
    tool_use_event_id: str      # the log row IS the request; nothing else needed

@dataclass
class ToolOutcome:
    tool_use_event_id: str
    is_error: bool

@dataclass
class ReductionResult:
    tier: str                   # cleared_tool_results | summarised | nothing_to_do
    folded_events: int

@dataclass
class InputApplied:
    applied: int
    interrupted: bool           # stopped at a user.interrupt

@dataclass
class ReduceInput:
    session_id: str
    thread_id: str
    idempotency_key: str        # the summarising tier is a model call, so it
                                # needs the same protection call_model has

@dataclass
class CloseTurnInput:
    session_id: str
    thread_id: str
    stop_reason: dict           # {"type": "end_turn"} etc
    claim_interrupt: bool = False   # mark the queued interrupt processed first:
                                    # its position is what tells a reader which
                                    # period it ended

@dataclass
class FailTurnInput:
    session_id: str
    thread_id: str
    error_type: str
    message: str
    retry_status: str           # retrying | exhausted | terminal

@dataclass
class Usage:
    input_tokens: int
    output_tokens: int
```

## Activities

Eight. Each is a thin, typed wrapper over a function that already exists,
so the harness stays testable without a Temporal server.

```python
@activity.defn
async def open_turn(i: TurnInput) -> SessionSnapshot:
    """Emit session.status_running + thread_status_running, return what the
    workflow decides with. Combines load and bracket: one round trip, and
    the snapshot is read once per turn rather than once per step."""

@activity.defn
async def apply_input(i: TurnInput) -> InputApplied:
    """Mark queued input processed, STOPPING at a user.interrupt -- an
    interrupt must stay queued until the loop reaches a safe point, or the
    follow-up message merges into the period it was meant to end."""

@activity.defn
async def call_model(i: CallModelInput) -> ModelCallResult:
    """Project the log to messages, make ONE model request, emit
    span.model_request_start/end, agent.message, and agent.tool_use per
    call. Raises the four client errors; the workflow decides what each
    means. Idempotent on idempotency_key."""

@activity.defn
async def run_tool(i: RunToolInput) -> ToolOutcome:
    """Execute one tool and emit its agent.tool_result. maximum_attempts=1:
    tool calls are not idempotent, and the agent is better placed than we
    are to decide whether to retry a failed one. Returns the existing
    result if one is already logged."""

@activity.defn
async def reduce_context(i: ReduceInput) -> ReductionResult:
    """Reclaim context cheapest-first: clear old tool results (free), and
    only summarise if that was not enough. Emits the compaction mark."""

@activity.defn
async def close_dangling(i: TurnInput) -> int:
    """Answer every unanswered agent.tool_use with a synthetic is_error
    result. At-most-once. Runs on recovery, before anything steps again --
    a step on an unclosed log builds an invalid request and fails in a way
    that looks like a model error."""

@activity.defn
async def close_turn(i: CloseTurnInput) -> Usage:
    """Emit thread_status_idle, session.usage, session.status_idle."""

@activity.defn
async def fail_turn(i: FailTurnInput) -> None:
    """Emit session.error, thread_status_terminated, status_terminated."""
```

`close_turn` and `fail_turn` run inside a detached cancellation scope, or
a cancelled workflow leaves the session `running` forever.

## The workflow

```python
@workflow.defn
class SessionTurn:
    def __init__(self):
        self._interrupted = False
        self._input_waiting = False

    @workflow.signal
    def input_arrived(self, kind: str) -> None:
        self._input_waiting = True
        if kind == "interrupt":
            self._interrupted = True

    @workflow.query
    def state(self) -> dict:
        return {"interrupted": self._interrupted}

    @workflow.run
    async def run(self, i: TurnInput) -> str:
        s = await act(open_turn, i, ...)
        if not s.sandbox_alive:
            await act(fail_turn, FailTurnInput(..., "sandbox_unavailable", ...))
            return "error"
        await act(close_dangling, i, ...)      # no-op on a clean start
        applied = await act(apply_input, i, ...)

        tokens, stop, compactions = 0, "end_turn", 0
        try:
            for step in range(MAX_STEPS):
                if self._interrupted:              stop = "end_turn";      break
                if not self._affordable(s.budget): stop = "budget_reached"; break
                if tokens > s.context_window * 0.7:
                    await act(reduce_context, i, ...)
                try:
                    r = await act(call_model, CallModelInput(
                        i.session_id, i.thread_id,
                        workflow.info().workflow_id + f":{step}"), ...)
                except ActivityError as e:
                    if isinstance(e.cause, ContextOverflow) and compactions < 2:
                        compactions += 1
                        if (await act(reduce_context, i, ...)).tier != "nothing_to_do":
                            continue
                    raise
                tokens = r.input_tokens
                if not r.tool_use_event_ids:
                    stop = r.stop_reason; break
                await asyncio.gather(*[
                    act(run_tool, RunToolInput(i.session_id, i.thread_id, t), ...)
                    for t in r.tool_use_event_ids])
            else:
                stop = "max_steps_reached"
        except ActivityError as e:
            await act(fail_turn, ...)
            return "error"
        await act(close_turn, CloseTurnInput(..., {"type": stop}), ...)
        return stop
```

Everything in the loop is a decision over returned facts. `tokens` lives
in workflow state, so deciding whether to compact costs no round trip.

## The state machine

Four machines run at once. Keeping them apart is most of the design.

```
1. EVENT          queued (processed_at NULL) ──▶ processed
2. THREAD         idle ──▶ running ──▶ idle | terminated
3. SESSION        idle ──▶ running ──▶ idle | terminated      (aggregate over threads)
4. WORKFLOW       Running ──▶ Completed | Failed | Terminated
```

The session's is **derived**: it turns `running` when the first thread starts
and `idle` when the last one stops. Nothing owns it directly, which is why both
transitions are conditional UPDATEs -- two threads arriving or leaving in the
same microsecond must not both emit the event.

### The workflow's own progression

```
                      signal-with-start (thread_id)
                                  │
                                  ▼
                            ┌───────────┐
                            │  OPENING  │  open_turn
                            └─────┬─────┘
                       sandbox    │    sandbox
                        gone      │     alive
                    ┌─────────────┴──────────────┐
                    ▼                            ▼
              ┌──────────┐                 ┌───────────┐
              │  FAILING │                 │ REPAIRING │  close_dangling
              └────┬─────┘                 └─────┬─────┘
                   │                             ▼
                   │                       ┌───────────┐
                   │                       │  APPLYING │  apply_input
                   │                       └─────┬─────┘
                   │                             ▼
                   │                 ╔═══════════════════════╗
                   │      ┌─────────▶║       STEPPING        ║
                   │      │          ║      call_model       ║
                   │      │          ╚══╤═════════╤════════╤═╝
                   │      │  ContextOverflow      │        │ tool_use
                   │      │             │         │        ▼
                   │      │             ▼         │  ┌──────────────┐
                   │      │       ┌──────────┐    │  │ RUNNING TOOLS│
                   │      └───────│ REDUCING │    │  │  run_tool xN │
                   │              └────┬─────┘    │  └──────┬───────┘
                   │      nothing_to_do │         │         │
                   │                    ▼         │         │
                   │              (raise) ────────┤         │
                   │                              │         │
                   │        end_turn | max_tokens │         │
                   │        interrupted | budget  │         │
                   │        max_steps             │         │
                   │                              ▼         │
                   │                        ┌──────────┐    │
                   └───────────────────────▶│ CLOSING  │◀───┘
                                            │close_turn│
                                            └────┬─────┘
                                                 ▼
                                             COMPLETED
```

`REDUCING` is also entered proactively from `STEPPING` when the last request
passed 70% of the window -- the workflow carries `input_tokens` in its own
state, so deciding costs no round trip.

## Activities, DB, and events

Every activity begins with a read: workflow code cannot touch Postgres, so all
I/O is here and the workflow passes only ids.

| # | activity | reads | writes | emits |
|---|---|---|---|---|
| 1 | `open_turn` | `sessions`, `session_threads`, sandbox liveness | `sessions.status` (cond.), `session_threads.status` | `session.status_running` *(first thread only)*, `session.thread_status_running` |
| 2 | `close_dangling` | `events` unanswered `agent.tool_use` | `events` | `agent.tool_result` xN, `is_error` |
| 3 | `apply_input` | `events` where `processed_at IS NULL` | `events.processed_at` | — *(it makes queued events visible, it does not add any)* |
| 4 | `reduce_context` | `events` (whole log) | `events` | `agent.tool_result_cleared` xN **or** span pair + `agent.thread_context_compacted` |
| 5 | `call_model` | `events` via `read_for_model`, `sessions` | `events` | `span.model_request_start`, `agent.message`?, `agent.tool_use` xN, `span.model_request_end` |
| 6 | `run_tool` | one `agent.tool_use` row, `sessions.sandbox_id` | `events` | `agent.tool_result` |
| 7 | `close_turn` | `session_threads`, `events` spans | `session_threads.status`, `sessions.status` (cond.), `sessions.usage` | `session.thread_status_idle`, `session.usage`, `session.status_idle` *(last thread only)* |
| 8 | `fail_turn` | `sessions` | `session_threads.status`, `sessions.status` | `session.error`, `session.thread_status_terminated`, `session.status_terminated` |

**Single-writer rules**, worth stating because they are what keep the machines
from disagreeing:

- `sessions.status` is written **only** by `open_turn`, `close_turn` and
  `fail_turn`, and the first two use conditional UPDATEs.
- `session_threads.status` is written only by the same three.
- `events.processed_at` is assigned only by `append` and `mark_processed`.
- No activity ever UPDATEs an event. The log is append-only; compaction and
  clearing add marks that the projection reads.

## API touchpoints

| method | path | does | then |
|---|---|---|---|
| `POST` | `/v1/sessions` | insert `sessions` + primary `session_threads`, provision sandbox, queue `initial_events` | signal-with-start `ThreadTurn(thread_id)` if any input |
| `POST` | `/v1/sessions/{id}/events` | queue each event (`processed_at NULL`), return **202** | signal-with-start `ThreadTurn`, `kind` from the event type |
| `GET` | `/v1/sessions/{id}` | `sessions` row | — |
| `GET` | `/v1/sessions/{id}/events` | `events` asc, filtered | — |
| `GET` | `/v1/sessions/{id}/events/stream` | tail from a `processed_at` cursor | — |
| `GET` | `/v1/sessions/{id}/threads` | `session_threads` | — |
| `POST` | `/v1/sessions/{id}/archive` | must be idle; set `archived_at` | terminate any `ThreadTurn` |
| `DELETE` | `/v1/sessions/{id}` | must be idle; cascade events, destroy sandbox | terminate any `ThreadTurn` |

**The write comes first, always.** The API writes the event to Postgres and
acknowledges it, and only then rings the doorbell. Signal-with-start is one
call that either delivers to the running workflow or starts one and delivers --
so there is no window between "is something running?" and "start it", which is
exactly the race that stranded a message arriving mid-turn.

If the signal is lost, nothing is lost: the event is in the table with
`processed_at IS NULL`, and `BackstopSweep` finds queued input whose thread has
no running workflow.

## Timeouts

Temporal's model names exactly the four gaps we had. This is the table
that replaces `LEASE_SECONDS`, `MAX_ATTEMPTS`, `BACKOFF` and the deadline
we never wrote.

| activity | schedule_to_start | start_to_close | schedule_to_close | max attempts |
|---|---|---|---|---|
| `open_turn` | 30s | 10s | 1m | 3 |
| `apply_input` | 30s | 10s | 1m | 3 |
| `call_model` | 30s | 120s | 10m | 3 |
| `run_tool` | 30s | 60s | 60s | **1** |
| `reduce_context` | 30s | 120s | 5m | 2 |
| `close_dangling` | 30s | 30s | 2m | 3 |
| `close_turn` / `fail_turn` | 30s | 10s | 2m | 5 |

- **`schedule_to_start`** catches the bug we found by hand: a session
  claimed but never started because the pool was saturated.
- **`schedule_to_close`** is the turn deadline, bounding work *including*
  retries — the thing we had no way to express.
- **`workflow_run_timeout = 1h`** is the session lifetime cap. Session
  runtime is a billable dimension in the reference ($0.08/session-hour on
  `running` duration), so an unbounded `running` session costs money for
  as long as it is stuck.
- **`heartbeat_timeout = 30s`** on `run_tool` and `call_model` replaces
  `_Heartbeat` entirely.

Retry policy, mapping our taxonomy declaratively:

```python
RetryPolicy(initial_interval=1.5s, backoff_coefficient=2.0,
            maximum_interval=120s, maximum_attempts=3,
            non_retryable_error_types=["ModelRejected", "ProviderError",
                                       "ContextOverflow"])
```

`ContextOverflow` is non-retryable *as an activity* and handled by the
workflow, which compacts and steps again. `ModelUnavailable` keeps its
`retry_after`; Temporal's backoff already jitters.

A timeout still deserves fewer attempts than a rate limit — it was
probably billed in full — so `maybe_charged` failures raise a distinct
non-retryable type and the workflow allows exactly one re-step.

## Threads are child workflows

This settles the question left open at P6: threads do **not** get their
own leases, because there are no leases.

```
SessionTurn      workflow_id = session_id
   └─ ThreadTurn workflow_id = f"{session_id}:{thread_id}"
```

Cross-posting (`agent.thread_message_sent` / `_received`) is a signal
between parent and child. `ParentClosePolicy.TERMINATE` cleans children
up when a session terminates. Each child keeps its own history, so a
long-running coordinator does not accumulate its children's events.

## What is deleted

| gone | ~lines |
|---|---|
| `sessions.lease_owner` / `lease_expires`, `claim`, `heartbeat`, `release` | 40 |
| `worker._Heartbeat` | 25 |
| `worker.LeaseLost` and the fencing | 10 |
| `sweeper.abandoned` / `sweep` / `run_forever` | 50 |
| `worker._advance`'s retry loop, `_sleep`, `BACKOFF`, `JITTER` | 40 |
| the dispatcher — **never written** | 30 |

`step()` survives intact, and so does everything it protects: the
projection, the pairing, the wire translation, the compaction cut. That
was always the part worth owning.

## What Temporal does not solve

**The backstop.** The API writes an event and rings the doorbell. If the
signal is lost or no workflow is running, the event sits `processed_at
IS NULL`. Something must periodically find sessions with queued input and
no running workflow, and start one. That is a much smaller thing than the
dispatcher we were going to build — start a workflow, do not drive a turn
— but it does not disappear.

**Versioning.** Every change to the workflow body needs `patched()` for
as long as any history can replay the old path. Cheap once the loop is
stable; the loop changed three times last week, which is the argument for
landing the gate before cutting over.

## Order

1. ~~`docs/TEMPORAL.md`~~ — this file.
2. ~~`harness/activities.py`~~ — the eight, as plain typed functions over
   the code that already exists, tested without a server.
3. ~~`harness/workflows.py`~~ — `SessionTurn` and the activity
   registration. Still to do: a replay test against the Temporal test
   environment's time-skipping server, and the worker entrypoint (sync
   activities need a ThreadPoolExecutor on the Worker).
4. ~~Swap `api/events.py`~~ — now `worker.dispatch`, which is
   signal-with-start.
5. ~~Delete the lease, the sweeper, and `worker._advance`.~~
6. **The backstop sweep** — still to do. Queued input whose thread has no
   running workflow, found on a timer and dispatched. It is the one thing
   Temporal does not remove, because the API writes to Postgres first and
   a lost signal leaves the row behind.
7. Multiagent: delegation, `thread_created`, and the `AgentSession`
   entity that would own child threads. Deliberately not built.
