"""The permission gate: whether a tool call may run, and what is still waiting.

Pure. Everything here is a decision over a policy dict or over events already in
the log, so the workflow can ask questions without the harness reaching the
world.

The shape is the reference's, and it is deliberately redundant: the event carries
a bare `evaluated_permission` string AND an `evaluation` object that repeats it
and names the policy that decided. We store `evaluation` whole rather than
flattening it, because a reader wants to know *why* a call was allowed, not only
that it was.
"""
from __future__ import annotations

AUTO, ASK, DENY = "auto", "always_ask", "always_deny"
ALLOW_P, ASK_P, DENY_P = "allow", "ask", "deny"

_PERMISSION = {AUTO: ALLOW_P, ASK: ASK_P, DENY: DENY_P}


def evaluate(permissions: dict | None, tool_name: str) -> tuple[str, dict]:
    """Decide one call. Returns (bare permission, the `evaluation` object).

    Most specific wins: a rule for the tool beats `*`, and the default is `auto`
    because a platform that gated everything by default would be unusable and a
    policy nobody set should not silently block work.
    """
    policy = (permissions or {}).get(tool_name) or (permissions or {}).get("*") or AUTO
    if policy not in _PERMISSION:
        policy = AUTO
    permission = _PERMISSION[policy]
    return permission, {"type": policy,
                        "evaluated_permission": {"type": permission}}


def needs_asking(event: dict) -> bool:
    return ((event.get("payload") or {}).get("evaluated_permission")) == ASK_P


def confirmations(events: list[dict]) -> dict[str, dict]:
    """The latest answer for each gated call, by `tool_use_id`.

    Latest wins: a client that answers twice has changed its mind, and the log's
    order is what says which answer came second.
    """
    out = {}
    for e in events:
        if e["type"] == "user.tool_confirmation" and e["processed_at"]:
            p = e.get("payload") or {}
            if p.get("tool_use_id"):
                out[p["tool_use_id"]] = p
    return out


def _unresolved_gated(events: list[dict]) -> list[dict]:
    resolved = {(e.get("payload") or {}).get("tool_use_id")
                for e in events if e["type"] == "agent.tool_result"}
    return [e for e in events
            if e["type"] == "agent.tool_use" and needs_asking(e)
            and e["id"] not in resolved]


def awaiting(events: list[dict]) -> list[str]:
    """Gated calls with neither a result nor an answer, oldest first.

    Derived rather than stored, so there is no worklist column to fall out of
    step with the log. This is what `stop_reason.requires_action.event_ids`
    carries, and answering fewer than all of them leaves the rest here -- which
    is what makes the gate a worklist rather than a flag.
    """
    answered = set(confirmations(events))
    return [e["id"] for e in _unresolved_gated(events) if e["id"] not in answered]


def answered(events: list[dict]) -> list[str]:
    """Gated calls a human has answered but which have not run yet.

    The other half of `awaiting`, and the two must stay disjoint: one is what the
    turn pauses on, the other is what resuming it dispatches. Collapsing them
    into a single "pending" list is what would make a partially answered
    worklist either re-pause on work it can do or dispatch work nobody approved.
    """
    ok = set(confirmations(events))
    return [e["id"] for e in _unresolved_gated(events) if e["id"] in ok]
