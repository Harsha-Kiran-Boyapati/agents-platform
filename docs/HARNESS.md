# 06-platform — the harness contract

The harness is everything that runs an agent session: the loop, the model
call, tool execution, the lease, retries, recovery. The reference calls
its whole managed runtime an *agent harness*, and so do we — `harness/`
is one module, not a sub-part sharing the name with a `runtime/` that
held the rest.

## The one rule

**One `step()` is one model request.**

It does not retry, compact, count steps, sleep, or know what a credit is.
Those are decisions about a *session* — none are answerable from a
messages array, and all of them need the store. They belong to `drive()`.

The property that falls out is the one everything else leans on:

> **Every model request originates from a runtime decision.**

There is no call the layer above did not choose to make. That is what
makes metering sound, what gives every attempt its own span with no new
event type, and what lets a budget be checked without the harness ever
learning what a credit is.

It is also what the name always claimed. A `step()` that took eight steps
was the bug; the loop was a session-level concern living somewhere it
could not see the session.

## The second rule

**The harness is stateless. It reads events and writes events.**

Everything needed to continue is in the log; everything produced goes
back to it. A turn can pause for a human — a tool confirmation — and
resume hours later, in a different process, after a deploy. So there is
no resume path, because resume is the only path.

This is enforced, not promised. `step`, `compact`, `client` and `tools`
**cannot import `store` or `sandbox`**, and a test says so:

```python
def test_the_pure_half_cannot_reach_the_store():
    for mod in ("step", "compact", "client", "tools"):
        src = (HARNESS / f"{mod}.py").read_text()
        assert "from store" not in src and "from sandbox" not in src
```

Crude, and it would have caught every drift we have actually had. A
folder enforces nothing; this does.

## Layering

```
harness/   ──▶ ToolRegistry (protocol)
                  tools/   ──▶ Sandbox (protocol)
                                 sandbox/   ──▶ nothing of ours
```

The harness decides *that* a tool runs and never learns where. Assembly
— which tools a session gets, pointed at which box — is `tools.registry_for(session)`,
one layer down, which is what lets `harness/` import `tools` without ever
importing `sandbox`.

| file | may import |
|---|---|
| `harness/step, compact, client, tools` | nothing of ours |
| `harness/worker, sweeper` | `store`, `tools` |
| `tools/` | `sandbox` |
| `sandbox/` | — |

## The surface

```python
# the pure half
def step(*, agent, events, tools, emit, model_call=None, interrupted=...) -> str
def compact.reduce(*, agent, events, emit, model_call=None) -> str
def compact.should_compact(agent, events) -> bool      # pure; no model call

class ToolRegistry(Protocol): definitions(); run(name, input)
class ToolResult:             text: str; is_error: bool

class HarnessError(RuntimeError)
class ModelUnavailable(HarnessError)   # retry_after, maybe_charged
class ContextOverflow(HarnessError)
class ModelRejected(HarnessError)
class ProviderError(HarnessError)

# the stateful half
def worker.drive(session_id, model_call=None, affordable=None) -> str
def worker.start_turn(session_id) -> bool
def sweeper.sweep() -> list[dict]
```

Functions are reached through their module (`step.step`, `worker.drive`),
never re-exported from `harness/__init__.py` — a re-exported `step` would
shadow the `harness.step` submodule and silently break anything
addressing it by path, monkeypatching included. Only types and errors are
re-exported.

### What `step` does

1. Project `events` → the model's `messages` array
2. **One** model request
3. Emit `span.model_request_start` / `end` (with `model`, `provider`,
   `model_usage`), `agent.message`, then `agent.tool_use` per call
4. Execute each tool through `tools`, emit `agent.tool_result` with
   `tool_use_id` set to the **`agent.tool_use` event's id**
5. Return `tool_use` if the caller may step again, else the stop reason

### Why `emit` is injected

An earlier draft had `-> Iterator[Event]` with the caller appending. That
cannot work: `agent.tool_result.tool_use_id` is the *stored id* of the
`agent.tool_use` event, so the id must exist before the result can be
built, and a generator has no way to get it back. Injecting the sink
keeps the property that mattered — `harness/step.py` imports nothing from
`store` — while letting ids flow.

`model_call` is resolved inside the function, never as a default
argument: a default binds at definition time, which silently defeats
patching `client.call` in tests. That cost us a debugging session once.

## The error taxonomy is the contract

Four classes, because there are four things the runtime can do. A fifth
would have to earn a fifth action.

| raised | provider says | `drive()` does |
|---|---|---|
| `ModelUnavailable(retry_after, maybe_charged)` | 408, 425, 429, 500, 502, 504, unreachable | `status_rescheduled`, wait, step again |
| `ContextOverflow` | 400 + a context-length phrase | `compact.reduce()`, step again |
| `ModelRejected` | 400 malformed, 403 content policy | terminal `session.error`, **user-facing** |
| `ProviderError` | 401, 402, 404, 503 | terminal, **operator-facing** |

Verified against OpenRouter's documented codes, which settled three
things we had wrong:

- **402 is insufficient credits** — *our* account, not the user's
  request. It must never render to them as a rejection, which is why
  `ProviderError` is separate from `ModelRejected` rather than a flag.
- **503 is "no provider meets your routing requirements"** — a
  configuration constraint, not a blip. Retrying the identical request
  re-fails identically, so it no longer retries.
- **409 was never a documented code** and was in our retryable set for no
  reason.

Four more rules live with the retry, in `drive()`:

- **`Retry-After` is honoured** when the provider sends it, capped.
  Guessing 1.5s against a provider asking for 60 is not backoff.
- **Backoff is jittered.** Without it, every session retrying one outage
  marches in step.
- **The sleep polls.** A plain `sleep` sits between the only two points
  an interrupt can be observed, so honouring a 60-second `Retry-After`
  would swallow a cancel for a minute.
- **A timeout gets one retry, not three.** `maybe_charged` marks the case
  where the request very likely consumed tokens we will never see; the
  usual number of attempts pays for the same tokens twice more. The
  `session.status_rescheduled` event records the flag, so the waste is
  visible rather than silent.

## What `drive()` owns

```python
while steps < MAX_STEPS:
    if interrupted():            return "interrupted"
    if not affordable():         return "budget_reached"
    if should_compact(...):      reduce(...)
    try:                         stop = step(...)
    except ContextOverflow:      reduce(...) or fail; continue
    except ModelUnavailable:     rescheduled; sleep; continue
    except ProviderError:        terminal, operator-facing
    except ModelRejected:        terminal, user-facing
    if stop != "tool_use":       return stop
```

Plus the lease, the heartbeat that holds it across a slow tool, turn
bracketing, interrupt draining, and `session.usage`.

`affordable` is where credits enter and the only place they do: a
predicate checked between steps. The stop reason is `budget_reached`,
which is the reference's name for it — see `API.md`. Nothing about
credits crosses into the pure half.

## What is deliberately outside

| not the harness | whose |
|---|---|
| HTTP, SSE, pagination | `api/` |
| creating and killing sandboxes | the session lifecycle; `sandbox/` |
| running the actual tool | `ToolRegistry`; the harness only decides *that* one runs |
| deciding a permission | the caller — the harness reports the evaluation and stops |
| pricing tokens | a projection over the log; the harness records facts, not costs |

If the harness needs a database handle, the contract has leaked.

## Why building this ourselves is safe

The loop was never the risky part — it is fifty lines. The risk is
entirely in **message-array invariants**, and it is a finite, known list,
which is what `step()` still owns after everything else moved out:

1. Every `tool_use` is answered by a `tool_result` in the *next* user
   message — all of them, in order. An unanswered block makes the history
   unusable. An interrupt mid-batch still emits synthetic `is_error`
   results for the calls that did not run.
2. Thinking blocks are echoed back verbatim, in sequence.
3. Parallel tool calls are **N events but one message**. Group by the run
   of `tool_use` events from one request, then collect results by
   `tool_use_id` — *not* by span boundaries, which fall on either side in
   different live sessions (`FINDINGS.md` §4).
4. `stop_reason` drives the caller: `tool_use` continues, `end_turn`
   stops, `max_tokens` is a truncation that must not read as completion.
5. Events with `processed_at: null` are skipped. They never happened.

All are properties of `to_messages(events)`, a pure function — so one
property test covers them:

> for any prefix of any recorded event log, `to_messages()` produces a
> valid request

Two more reasons the fear is smaller than it looks:

- **Reversible by construction.** No framework type appears in any table
  or endpoint, so the engine sits behind the contract.
- **The alternative was considered.** The SDK ships
  `client.beta.messages.tool_runner(...)`, which runs the agentic loop
  over your own tools. Rejected for one reason: it runs to **completion
  internally**, so it cannot pause durably for a confirmation — which is
  P4's whole point, and the reason the unit is `step()` and not `run()`.

## Open

- **The gate.** `evaluated_permission` is hardcoded to `"allow"` in
  `step()`. P4 turns it into a policy evaluation, and a blocked call ends
  the period with `requires_action` carrying `event_ids` — the worklist a
  client answers with `user.tool_confirmation`.
- **Credits.** `affordable()` is a hook with a default of "yes". The
  rates table, the `bearer` split between user-borne and platform-borne
  spend, and session-runtime metering are unbuilt. Note for whoever does
  it: runtime must be measured on `events.created_at`, never
  `processed_at` — that column is a sequence number wearing a timestamp
  and does not track wall clock.
- **An in-flight model request is not aborted** on interrupt. The
  reference stops immediately; `urllib` is blocking, so ours completes
  and is discarded. Bounded to one request, the same bargain we already
  make for a tool that is already executing.
