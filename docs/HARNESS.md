# 06-platform — the harness contract

The harness is the thing that runs one agent turn. It sits under the API
layer and above the model. This file is its contract, written before it
exists, because everything else has been designed contract-first.

## The one rule

**The harness is stateless. It reads events and yields events.**

It holds nothing across calls. Everything it needs to continue is in the
log, and everything it produces goes back into the log. That is what
makes the "events are the source of truth" decision pay for itself — and
it is not a style preference, it is forced:

A turn can pause for a human (a tool confirmation) and resume hours
later, in a different process, after a deploy. A harness that is a
long-lived generator holding a half-finished message array cannot survive
that. So the unit is not `run()`, it is **`step()`**.

```python
def step(*, agent: dict,
            events: list[Event],
            tools: ToolRegistry,
            emit: Callable[..., Event],
            model_call=client.call) -> str:
    """Advance the turn as far as it can go, emitting events as they happen.
    Returns a stop reason when the turn is done or blocked."""
```

**Built with an injected `emit`, not a yielded iterator.** The draft above
this said `-> Iterator[Event]` with the caller appending. That cannot
work: `agent.tool_result.tool_use_id` is the *stored id* of the
`agent.tool_use` event, so the id has to exist before the result can be
built, and a plain generator has no way to get it back. Injecting the sink
keeps the same property that mattered — `harness/` imports nothing from
`store/` — while letting ids flow. `model_call` is injected for the same
reason, and is what the tests stub.

Call it with the whole log; it works out where it is. Kill the process
mid-turn, call it again with the log plus whatever arrived, and it picks
up. There is no resume path to write because resume is the only path.

## What it does

1. Project `events` → the model's `messages` array.
2. Call the model.
3. Emit, in the order the live platform emits them:
   - `span.model_request_start`
   - `agent.thinking` (progress signal; no content)
   - `span.model_request_end` with `model_usage`
   - `agent.message` for text content
   - `agent.tool_use` per tool call, **after** the span closes
4. Execute each tool through `tools`, emit `agent.tool_result` with
   `tool_use_id` set to the **`agent.tool_use` event's id**.
5. Loop from 1 while the last model response asked for tools.
6. Return when the model stops asking, or when a tool needs confirmation.

## What it does not do

Deliberately, because each of these is somebody else's job:

| Not the harness | Whose |
|---|---|
| Writing events to Postgres | the API layer, which appends what `step` yields |
| HTTP, SSE, pagination | the API layer |
| `session.status_running` / `_idle`, `session.usage` | the API layer — turn bracketing is not the harness's business |
| Creating or killing sandboxes | the session lifecycle |
| Running the actual tool | `ToolRegistry` — the harness only decides *that* a tool runs |
| Deciding a permission | the caller; the harness reports the evaluation and stops |
| Retry / backoff | a layer above, so a retry is visible as `rescheduling` in the log |

If the harness needs a database handle, the contract has leaked.

## Types

```python
@dataclass(frozen=True)
class AgentConfig:            # the resolved snapshot, never an agent row
    model: str
    system: str | None
    tools: list[dict]         # wire-shape tool definitions
    max_tokens: int = 4096

class ToolRegistry(Protocol):
    def definitions(self) -> list[dict]: ...
    def run(self, name: str, input: dict) -> ToolResult: ...

@dataclass(frozen=True)
class ToolResult:
    content: list[dict]       # content blocks, verbatim
    is_error: bool = False
```

`projections/trace.py` defines its own trace shape rather than importing
`harness.trace.Trace` from the repo root — this module imports nothing
from outside itself, which is what lets `06-platform/harness/` share a
name with the repo-level package harmlessly.

`Event` is the platform's event type from API.md — `{id, type,
processed_at, **payload}`. The harness yields the same shapes the real
platform emits, which is the whole reason the vocabulary was pinned
against a live session first.

## How the API layer uses it

```python
def take_turn(session_id: str) -> Iterator[Event]:
    log.append(session_id, "session.status_running")
    events = log.read(session_id)
    agent = sessions.get(session_id).agent_snapshot

    for ev in harness.step(agent=agent, events=events,
                           tools=sandbox_tools(session_id), client=client):
        log.append(session_id, ev)      # durable BEFORE it is streamed
        yield ev

    log.append(session_id, "session.usage", usage=totals(events))
    log.append(session_id, "session.status_idle", stop_reason={"type": "end_turn"})
```

Twelve lines, and the shape of them is the argument: the harness never
sees `log`, and the API layer never sees a message array.

**Durable before streamed.** An event a client saw but the table did not
is a bug you cannot recover from; the reverse is just a reconnect.

## Why building this yourself is safe

The loop is not the risky part — it is about fifty lines, and
`01-frameworks/real_loop.py` already is one. The risk is entirely in
**message-array invariants**, and it is a finite, known list:

1. Every `tool_use` must be answered by a `tool_result` in the *next*
   user message — all of them, in order. An unanswered block makes the
   history unusable, which `04-memory/SPEC.md` already calls a storage
   invariant.
2. Thinking blocks must be echoed back verbatim, in their original
   sequence, or models that require them break on the next turn.
3. Parallel tool calls are **N events but one message**. The log holds
   one `agent.tool_result` per `agent.tool_use`, arriving as a run
   (`use, use, … result, result`); the wire needs all of a batch's
   results as N content blocks in a *single* user message. Verified, not
   assumed (`FINDINGS.md` §4).

   Group by the **run of `tool_use` events from one model request**, then
   collect results by `tool_use_id`. Do *not* group by span boundaries:
   `agent.tool_use` lands before `span.model_request_end` in one live
   session and after it in another, and `agent.message` falls on either
   side.
4. `stop_reason` drives the loop: `tool_use` continues, `end_turn`
   stops, `max_tokens` is a truncation you must not silently treat as
   completion.
5. **Events with `processed_at: null` are skipped.** They are queued, or
   permanently orphaned if the session terminated before reaching them —
   verified: a terminated session keeps an unprocessed `user.message` in
   its log forever. They did not happen, so they are not in the request.

All four are properties of `to_messages(events)`, which is a **pure
function**. So they are all covered by one property test:

> for any prefix of any recorded event log, `to_messages()` produces a
> valid request

That is the safety net, and it is cheaper to write than a day of
debugging a framework's opinion about your state. `utils/` already has
`openai_format.validate_request` and `close_dangling()` to check it with.

Two more reasons the fear is smaller than it looks:

- **The decision is reversible by construction.** No framework type
  appears in any table or endpoint, so the engine sits behind the
  contract. Swapping it touches this one module and nothing else. That
  was the point of stripping it.
- **The alternative was considered and rejected.** The SDK ships
  `client.beta.messages.tool_runner(...)`, which runs the agentic loop
  over your own tools and handles accumulation and pairing — no
  framework, no graph, no checkpointer. Rejected for one reason: it runs
  the loop to **completion internally**, so it cannot pause durably for a
  confirmation, which is this file's core rule and P4's whole point. It
  stays a reasonable escape hatch for a no-gate build, and reading its
  source is the fastest way to check our accumulation against a correct
  implementation.

## Open

- **Compaction.** When the projected message array exceeds the window,
  something must summarise and emit `agent.thread_context_compacted`.
  Not in the first slice, but the event exists so the log can record it.
- **Where usage totals are summed.** The harness sees per-request
  `model_usage`; `session.usage` is cumulative. Currently the API layer
  sums. If that gets awkward, the alternative is a projection over the
  log, which is more honest and slower.
