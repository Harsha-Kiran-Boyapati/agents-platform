"""step(): advance a session as far as it can, emitting events.

Stateless. Everything needed to continue is in `events`; everything produced
goes back into the log through `emit`. Kill the process mid-flight, call it
again with the log, and it picks up -- there is no resume path because resume
is the only path.

`emit` is injected rather than the events being yielded, for one reason:
`agent.tool_result.tool_use_id` is the *stored id* of the `agent.tool_use`
event, so the id must exist before the result can be built. The harness still
imports nothing from `store`.
"""
from __future__ import annotations

import time
from typing import Callable

from projections import messages as projection

from . import client, compact
from .tools import ToolRegistry

MAX_STEPS = 8        # a turn that wants more than this is looping
MAX_ATTEMPTS = 3     # per model request, for retryable failures
BACKOFF = 1.5


def step(*, agent: dict, events: list[dict], tools: ToolRegistry,
         emit: Callable[..., dict], model_call: Callable | None = None,
         interrupted: Callable[[], bool] = lambda: False) -> str:
    """Run until the model stops asking for tools. Returns a stop reason.

    `interrupted` is checked between model requests and between tool calls --
    the two places it is safe to stop. A tool already executing is allowed to
    finish, which is why the reference says an interrupt "can take longer to
    apply while tool calls are running"."""
    # resolved here, not as a default argument: a default binds at definition
    # time, which silently defeats patching client.call in tests
    call = model_call or client.call
    defs = tools.definitions()
    for _ in range(MAX_STEPS):
        if interrupted():
            return "interrupted"
        if compact.should_compact(agent, events):
            mark = compact.compact(agent=agent, events=events, emit=emit, model_call=call)
            if mark:
                events.append(mark)   # so to_messages below actually folds it
        msgs = projection.to_messages(agent, events)
        emit("span.model_request_start")
        reply = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                reply = call(msgs, defs, model=agent["model"]["id"])
                break
            except Exception as e:
                # a context overflow is not retryable as-is, but it IS fixable:
                # compact and try the smaller request rather than dying
                if getattr(e, "overflow", False) and attempt < MAX_ATTEMPTS:
                    mark = compact.compact(agent=agent, events=events, emit=emit,
                                           model_call=call)
                    if mark:
                        events.append(mark)
                        msgs = projection.to_messages(agent, events)
                        continue
                retryable = getattr(e, "retryable", False)
                last = attempt == MAX_ATTEMPTS
                if retryable and not last:
                    # visible in the log, not hidden in a server metric
                    emit("session.status_rescheduled",
                         retry_status={"type": "retrying", "attempt": attempt},
                         message=str(e)[:200])
                    time.sleep(BACKOFF ** attempt)
                    continue
                emit("span.model_request_end", is_error=True)
                emit("session.error", error={
                    "type": "model_request_failed", "message": str(e)[:500],
                    "retry_status": {"type": "exhausted" if retryable else "terminal"}})
                return "error"

        emit("span.model_request_end", is_error=False,
             model_usage={"input_tokens": reply.usage.get("input_tokens", 0),
                          "output_tokens": reply.usage.get("output_tokens", 0)})

        if reply.text:
            events.append(emit("agent.message",
                               content=[{"type": "text", "text": reply.text}]))
        if not reply.tool_calls:
            return reply.stop_reason

        uses = []
        for tc in reply.tool_calls:
            ev = emit("agent.tool_use", name=tc["name"], input=tc["input"],
                      call_id=tc["call_id"], evaluated_permission="allow")
            events.append(ev)
            uses.append((ev, tc))
        for ev, tc in uses:                      # N uses -> N results, paired by id
            if interrupted():
                # every use still needs an answer, or the message array is invalid
                events.append(emit("agent.tool_result", tool_use_id=ev["id"],
                                   call_id=tc["call_id"], is_error=True,
                                   content=[{"type": "text",
                                             "text": "interrupted before this call ran"}]))
                continue
            res = tools.run(tc["name"], tc["input"])
            events.append(emit("agent.tool_result", tool_use_id=ev["id"],
                               call_id=tc["call_id"], is_error=res.is_error,
                               content=[{"type": "text", "text": res.text}]))
        if interrupted():
            return "interrupted"
    return "max_steps"
