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

from typing import Callable

from projections import messages as projection

from . import client
from .tools import ToolRegistry

MAX_STEPS = 8   # a turn that wants more than this is looping


def step(*, agent: dict, events: list[dict], tools: ToolRegistry,
         emit: Callable[..., dict], model_call=client.call) -> str:
    """Run until the model stops asking for tools. Returns a stop reason."""
    defs = tools.definitions()
    for _ in range(MAX_STEPS):
        msgs = projection.to_messages(agent, events)
        emit("span.model_request_start")
        try:
            reply = model_call(msgs, defs, model=agent["model"]["id"])
        except Exception as e:
            emit("span.model_request_end", is_error=True)
            emit("session.error", error={"type": "model_request_failed",
                                         "message": str(e)[:500],
                                         "retry_status": {"type": "terminal"}})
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
            res = tools.run(tc["name"], tc["input"])
            events.append(emit("agent.tool_result", tool_use_id=ev["id"],
                               call_id=tc["call_id"], is_error=res.is_error,
                               content=[{"type": "text", "text": res.text}]))
    return "max_steps"
