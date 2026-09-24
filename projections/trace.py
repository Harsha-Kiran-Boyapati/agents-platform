"""to_trace(): the log -> a span tree for an operator.

Defines its own shape rather than importing the repo's harness.trace -- this
module imports nothing from outside itself.

Tool spans are synthesised: the contract has no tool span, so pair
agent.tool_use to agent.tool_result on tool_use_id and time them from the two
processed_at values. Siblings, never nested: tool events land between model
spans, and agent.message falls on either side of a span close.
"""
from __future__ import annotations


def to_trace(events: list[dict]) -> dict:
    spans, open_model, by_id = [], None, {}
    tokens_in = tokens_out = 0
    for e in events:
        if e.get("processed_at") is None:
            continue
        t, p = e["type"], (e.get("payload") or {})
        if t == "span.model_request_start":
            open_model = {"kind": "model", "start": e["processed_at"], "end": None}
            spans.append(open_model)
        elif t == "span.model_request_end":
            if open_model:
                open_model["end"] = e["processed_at"]
                u = p.get("model_usage") or {}
                open_model["tokens_in"] = u.get("input_tokens", 0)
                open_model["tokens_out"] = u.get("output_tokens", 0)
                tokens_in += open_model["tokens_in"]
                tokens_out += open_model["tokens_out"]
                open_model = None
        elif t == "agent.tool_use":
            s = {"kind": "tool", "name": p.get("name"), "start": e["processed_at"],
                 "end": None, "is_error": None}
            by_id[e["id"]] = s
            spans.append(s)
        elif t == "agent.tool_result":
            s = by_id.get(p.get("tool_use_id"))
            if s:
                s["end"] = e["processed_at"]
                s["is_error"] = bool(p.get("is_error"))
    for s in spans:                      # a crash leaves these open; say so
        s["seconds"] = (s["end"] - s["start"]).total_seconds() if s["end"] else None
    return {"spans": spans, "tokens_in": tokens_in, "tokens_out": tokens_out,
            "unclosed": sum(1 for s in spans if s["end"] is None)}
