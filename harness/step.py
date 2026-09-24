"""step(): one model request, and the tools that request asked for.

Stateless. Everything needed to continue is in `events`; everything produced
goes back into the log through `emit`. Kill the process mid-flight, call it
again with the log, and it picks up -- there is no resume path because resume
is the only path.

**One step is one model request.** It does not retry, compact, count steps,
sleep, or know what a credit is. Those are decisions about a session, and they
belong to whoever owns the session -- which is the `ThreadTurn` workflow. The
rule that
falls out is the one metering depends on:

    every model request originates from a runtime decision

so there is no call the layer above did not choose to make, and every attempt
gets its own span instead of N attempts sharing one.

`emit` is injected rather than the events being yielded, for one reason:
`agent.tool_result.tool_use_id` is the *stored id* of the `agent.tool_use`
event, so the id must exist before the result can be built. The harness still
imports nothing from `store`.
"""
from __future__ import annotations

from typing import Callable

from projections import messages as projection

from . import client
from .tools import ToolRegistry


def step(*, agent: dict, events: list[dict], tools: ToolRegistry,
         emit: Callable[..., dict], model_call: Callable | None = None,
         interrupted: Callable[[], bool] = lambda: False) -> str:
    """Advance by one model request. Returns a stop reason.

    `tool_use` means the model asked for tools, they ran, and the caller may
    step again. Anything else ends the period.

    Raises `client.HarnessError`: the caller decides whether that is a retry,
    a compaction, or the end of the session.

    `interrupted` is checked before the request and between tool calls -- the
    two places it is safe to stop. A tool already executing is allowed to
    finish, which is why the reference says an interrupt "can take longer to
    apply while tool calls are running".
    """
    # resolved here, not as a default argument: a default binds at definition
    # time, which silently defeats patching client.call in tests
    call = model_call or client.call
    if interrupted():
        return "interrupted"

    msgs = projection.to_messages(agent, events)
    emit("span.model_request_start")
    try:
        reply = call(msgs, tools.definitions(), model=agent["model"]["id"])
    except Exception:
        # the span closes on the way out, so a failed attempt is still one
        # start and one end rather than an orphan
        emit("span.model_request_end", is_error=True)
        raise
    emit("span.model_request_end", is_error=False,
         model=reply.model, provider=reply.provider,
         model_usage=dict(reply.usage))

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
    return "interrupted" if interrupted() else "tool_use"
