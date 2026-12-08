"""The eight activities: everything a turn does that touches the world.

Plain typed functions, deliberately. Temporal registration lives in
`harness/workflows.py`, so these stay unit-testable with nothing but a
database -- and so the loop's logic can be exercised without a server.

Two rules shape every one of them, both from docs/TEMPORAL.md:

**Idempotent given the log.** Temporal delivers at least once: an activity can
succeed, its worker die before reporting completion, and the activity run
again. For `call_model` that is a second billed request; for `run_tool` it is
running the command twice. So anything with a side effect asks the log first
whether it already happened.

**Descriptors, not payloads.** What these return is stored in workflow history,
so they return ids and counts and write the content to the log. History records
what we decided; the log records what happened, and the log wins.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from projections import cost
import sandbox
from store import events as log
from store import keys, sessions
from tools import registry_for

from . import checkpoints, client, compact, gate
from . import tools as tools_mod
from .heartbeat import heartbeating

# not `log`, which is the event store in this module
_logger = logging.getLogger(__name__)


# ---- types ------------------------------------------------------------------

@dataclass
class TurnInput:
    session_id: str
    thread_id: str


@dataclass
class SessionSnapshot:
    agent: dict
    context_window: int
    budget: dict | None = None
    # What the provider counted for the last request, read from the log. The
    # compaction trigger starts from this rather than from zero: a counter that
    # resets each turn can only fire after a request *within* the turn.
    tokens: int = 0


@dataclass
class CallModelInput:
    session_id: str
    thread_id: str
    idempotency_key: str


@dataclass
class ModelCallResult:
    stop_reason: str                                  # end_turn | tool_use | max_tokens
    tool_use_event_ids: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    span_event_id: str = ""


@dataclass
class RunToolInput:
    session_id: str
    thread_id: str
    tool_use_event_id: str
    instance: str = ""      # the sandbox this turn is using; "" only in tests


@dataclass
class ToolOutcome:
    tool_use_event_id: str
    is_error: bool


@dataclass
class ReduceInput:
    session_id: str
    thread_id: str
    idempotency_key: str


@dataclass
class ReductionResult:
    tier: str                                         # cleared | summarised | nothing_to_do
    folded_events: int = 0


@dataclass
class InputApplied:
    applied: int
    interrupted: bool


@dataclass
class CloseSandboxInput:
    session_id: str
    instance: str


@dataclass
class GateStatus:
    awaiting: list[str]      # gated, unanswered -- the turn pauses on these
    answered: list[str]      # gated, answered, not yet run -- resuming runs these


@dataclass
class CloseTurnInput:
    session_id: str
    thread_id: str
    stop_reason: dict
    claim_interrupt: bool = False


@dataclass
class FailTurnInput:
    session_id: str
    thread_id: str
    error_type: str
    message: str
    retry_status: str = "terminal"


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    active_seconds: float = 0.0
    list_cost: dict = field(default_factory=dict)


def _attempt() -> int:
    """Which try this is. Reads Temporal's activity context when there is one,
    so the activity stays a plain function everywhere else."""
    try:
        from temporalio import activity
        return activity.info().attempt
    except Exception:
        return 1


def _non_retryable(e: Exception) -> Exception:
    """Ask Temporal to stop retrying this one. Falls back to the original
    exception outside a worker, so the activity stays a plain function."""
    try:
        from temporalio.exceptions import ApplicationError
        return ApplicationError(str(e), type=type(e).__name__, non_retryable=True)
    except Exception:
        return e


def _emit(session_id: str, thread_id: str):
    return lambda t, **p: log.append(session_id, t, thread_id=thread_id, **p)


# ---- the eight --------------------------------------------------------------

def open_turn(i: TurnInput) -> SessionSnapshot:
    """Bracket the turn and hand the workflow what it decides with.

    Load and bracket together: one round trip, and the agent snapshot is read
    once per turn rather than once per step. Re-running is a no-op because the
    status is already `running`.
    """
    s = sessions.get(i.session_id)
    if s is None:
        raise KeyError(i.session_id)
    thread = sessions.thread(i.thread_id)
    agent = thread["agent_snapshot"] if thread else s["agent_snapshot"]
    if thread is None or thread["status"] != "running":
        emit = _emit(i.session_id, i.thread_id)
        # the session bracket wraps the thread bracket, and belongs to whichever
        # thread arrives first -- a session is running while ANY thread is
        if sessions.begin_session(i.session_id):
            emit("session.status_running")
        sessions.set_thread_status(i.thread_id, "running")
        emit("session.thread_status_running", agent_name=agent["name"],
             session_thread_id=i.thread_id)
    # `read_for_model` starts at the last compaction, so a request counted before
    # one is not mistaken for the size of what the model would be sent now
    return SessionSnapshot(agent=agent, context_window=compact.window_for(agent),
                           budget=s.get("budget"),
                           tokens=compact.last_request_tokens(
                               log.read_for_model(i.session_id)))


def apply_input(i: TurnInput) -> InputApplied:
    """Mark queued input processed, stopping at a `user.interrupt`.

    Applying everything up front was a bug: it consumed the interrupt before
    the loop could observe it, so the follow-up message merged into the turn
    it was meant to end. The interrupt stays queued until the turn closes --
    its position in the log is the disambiguation.
    """
    applied = 0
    for q in log.pending(i.session_id):
        if q["type"] == "user.interrupt":
            return InputApplied(applied, True)
        log.mark_processed(q["id"], i.session_id, i.thread_id)
        applied += 1
    return InputApplied(applied, False)


def more_input(i: TurnInput) -> bool:
    """Is there queued input this turn did not get to?

    Asked after the turn closes, from the log and not from the signal: the
    signal is a doorbell and a doorbell can be rung into a turn that is already
    ending. Input queued behind an interrupt, or that arrived mid-turn, is
    durable and unprocessed, and without this nothing starts the turn that
    should consume it -- the sweep the comments promised does not exist.

    Not for a session that has ended: a message to an archived or terminated
    session is refused at the edge, but one queued just before is not a reason
    to resurrect it.
    """
    s = sessions.get(i.session_id)
    if s is None or s["archived_at"] or s["status"] == "terminated":
        return False
    return bool(log.pending(i.session_id))


def call_model(i: CallModelInput) -> ModelCallResult:
    """One model request, and the `agent.tool_use` events it asked for.

    Ordering is a commit protocol. The span START goes first, so a crash leaves
    a dangling start -- visible evidence that we may have been billed for a
    request we never recorded. The span END goes LAST, carrying the key, so its
    presence means everything this request produced is in the log and a retry
    can return the same answer without calling the model again.

    Raises the four `client` errors. The workflow decides what each one means.
    """
    prior = log.model_request_by_key(i.session_id, i.idempotency_key)
    if prior:
        p = prior["payload"] or {}
        u = p.get("model_usage") or {}
        return ModelCallResult(
            stop_reason=p.get("stop_reason", "end_turn"),
            tool_use_event_ids=p.get("tool_use_event_ids") or [],
            input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
            model=p.get("model", ""), span_event_id=prior["id"])

    s = sessions.get(i.session_id)
    agent = s["agent_snapshot"]
    emit = _emit(i.session_id, i.thread_id)

    # Before the spend, not after. The check lives here rather than in the
    # workflow because the workflow cannot do I/O, and adding an activity per
    # step to ask "can we afford it" would cost a round trip to answer a
    # question the activity about to spend can answer for free. The whole log,
    # not `read_for_model`: cost is cumulative over the session and compaction
    # does not un-spend anything.
    if cost.exceeded(log.read(i.session_id), s.get("budget")):
        raise client.BudgetReached(
            f"session has reached its budget of {s['budget']['max_list_cost']}")

    # The person's cap, across everything they have spent and not just this
    # session. Here rather than at the API edge, so no field a caller can omit and
    # no session they can spread the spending across gets around it: this is the
    # last step before the money goes out, and it reads the log, not the request.
    over = keys.over_cap(s["owner"])
    if over is not None:
        raise client.BudgetReached(f"this key has spent its cap of ${over}")
    # and the ceiling over every guest together: a person's cap bounds one person, and
    # signing in with Google makes more people one click away
    over = keys.over_total_cap(s["owner"])
    if over is not None:
        raise client.BudgetReached(f"the platform's allowance for guests (${over}) is spent")

    # from the last compaction onward: everything before it is folded into the
    # summary anyway, so the read is bounded by the context window rather than
    # by how long the session has been running
    events = log.read_for_model(i.session_id)

    attempt = _attempt()
    if attempt > 1:
        # Temporal retries inside the activity, so without this the log would
        # lose the signal the reference emits for a transient failure
        emit("session.status_rescheduled",
             retry_status={"type": "retrying", "attempt": attempt})

    start = emit("span.model_request_start", idempotency_key=i.idempotency_key)
    msgs = _messages(agent, events)
    try:
        with heartbeating():
            reply = client.call(msgs, registry_for("", agent).definitions(),
                                model=agent["model"]["id"],
                                max_tokens=_max_tokens(agent))
    except client.ContextOverflow as e:
        emit("span.model_request_end", is_error=True,
             model_request_start_id=start["id"])
        # Name the size. An overflow the caller can act on says how big the
        # request was and how big the window is; the provider's own message says
        # neither, and "context length exceeded" is not actionable when the cause
        # is a system prompt nobody has measured.
        raise client.ContextOverflow(
            f"{e} (request {_request_bytes(msgs)} bytes across {len(msgs)} messages; "
            f"context window {compact.window_for(agent)} tokens)",
            status=e.status) from None
    except Exception as e:
        # close the span, WITHOUT the key -- an error end must never satisfy the
        # idempotency lookup. Three outcomes stay distinguishable: end(ok),
        # end(is_error), and a start with no end at all, which is the process
        # dying mid-call and the only case where spend is truly unaccounted.
        emit("span.model_request_end", is_error=True,
             model_request_start_id=start["id"])
        if getattr(e, "maybe_charged", False) and attempt >= 2:
            # a timeout after generation was probably billed in full, so the
            # policy's usual attempts would pay for the same tokens twice more.
            # Temporal owns the retry, so the only way to shorten it is to say
            # so here.
            raise _non_retryable(e) from e
        raise

    if reply.text:
        emit("agent.message", content=[{"type": "text", "text": reply.text}])
    ids = []
    for tc in reply.tool_calls:
        permission, evaluation = gate.evaluate(agent.get("permissions"), tc["name"])
        # both shapes, as the reference sends them: the bare string for a reader
        # that only wants the decision, and the object for one that wants to know
        # which policy made it
        ids.append(emit("agent.tool_use", name=tc["name"], input=tc["input"],
                        call_id=tc["call_id"], evaluated_permission=permission,
                        evaluation=evaluation)["id"])

    # last, and the only event carrying the key: this is the commit. The ids are
    # recorded on it rather than derived, so recovering the answer is one row
    # read instead of a scan bracketed by two spans.
    span = emit("span.model_request_end", is_error=False,
                # an explicit pointer to the start, as the reference's span does:
                # it pairs the two without relying on position, which is what
                # makes a start with no end a precise join rather than a scan
                model_request_start_id=start["id"],
                idempotency_key=i.idempotency_key, stop_reason=reply.stop_reason,
                tool_use_event_ids=ids, model=reply.model, provider=reply.provider,
                generation_id=reply.generation_id, model_usage=dict(reply.usage))
    return ModelCallResult(stop_reason=reply.stop_reason, tool_use_event_ids=ids,
                           input_tokens=reply.usage.get("input_tokens", 0),
                           output_tokens=reply.usage.get("output_tokens", 0),
                           model=reply.model, span_event_id=span["id"])


def _refuse(i: "RunToolInput", use_payload: dict, why: str) -> "ToolOutcome":
    """Answer a call that must not run.

    An answer, not a silence: every `agent.tool_use` owes the conversation a
    result or the message array is invalid, and the agent needs to read the
    refusal to choose something else.
    """
    _emit(i.session_id, i.thread_id)(
        "agent.tool_result", tool_use_id=i.tool_use_event_id,
        call_id=use_payload.get("call_id"), is_error=True,
        content=[{"type": "text", "text": why}])
    return ToolOutcome(i.tool_use_event_id, True)


def gate_status(i: TurnInput) -> GateStatus:
    """Which gated calls are still waiting, read from the log.

    Derived, never stored: a worklist column would be a second source of truth
    for something the events already answer, and it would fall out of step the
    first time a confirmation arrived while a turn was closing.
    """
    events = log.read(i.session_id)
    return GateStatus(awaiting=gate.awaiting(events), answered=gate.answered(events))


def _max_tokens(agent: dict) -> int:
    """The output ceiling: the agent's own, else the platform default.

    A reasoning model spends this on thinking before it writes a word, so a
    ceiling sized for the answer returns nothing -- see `client.DEFAULT_MAX_TOKENS`.
    """
    return int((agent.get("model") or {}).get("max_tokens") or client.DEFAULT_MAX_TOKENS)


def _request_bytes(messages: list[dict]) -> int:
    """Serialised size of what we tried to send. Bytes rather than tokens because
    we do not tokenize -- a count we can measure beats one we would estimate."""
    return len(json.dumps(messages, default=str).encode("utf-8"))


def start_sandbox(i: TurnInput) -> str:
    """Begin a sandbox for this turn, seeded from the session's filesystem state.

    Called lazily, before the first tool of a turn: a turn that only talks never
    provisions anything. Idempotent per turn by virtue of the workflow holding
    the id it returns -- a Temporal retry of this activity would create a second
    box, which is why the workflow calls it once and passes the result down.
    """
    s = sessions.get(i.session_id) or {}
    cfg = _sandbox_cfg(s)
    if cfg.get("lifecycle") != "session":
        return sandbox.backend().start(s.get("fs_snapshot"), template=cfg.get("template"))

    # ADR-0015: reconnect to the box this session kept, which resumes it if it
    # paused. Only when it is gone, start fresh from the files and serve them.
    b = sandbox.backend()
    kept = s.get("sandbox_instance")
    if kept and b.resume(kept):
        return kept
    instance = b.start(s.get("fs_snapshot"), keep=True, template=cfg.get("template"))
    sessions.set_instance(i.session_id, instance)
    if cfg.get("start"):
        # A fresh box has the files and no running server. Never waits, and a
        # failure here is not the turn's: the agent can restart it with a tool.
        b.background(instance, cfg["start"])
    return instance


def _sandbox_cfg(s: dict) -> dict:
    """The agent's sandbox config, frozen into the session at creation."""
    return ((s or {}).get("agent_snapshot") or {}).get("sandbox") or {}


def close_sandbox(i: "CloseSandboxInput") -> str | None:
    """Snapshot the filesystem, throw the machine away, and repoint the session.

    The previous handle is discarded only after the new one is stored, so a
    crash in between leaks a snapshot rather than losing a session's files.

    A `session`-lifecycle agent keeps the machine (ADR-0015): the files are
    still snapshotted, and the box is left to idle and pause on its own.
    """
    cfg = _sandbox_cfg(sessions.get(i.session_id) or {})
    if cfg.get("lifecycle") == "session":
        handle = sandbox.backend().keep(i.instance, cfg.get("idle_seconds"))
    else:
        handle = sandbox.backend().close(i.instance)
    if handle is None:
        # keep what we had -- but say so: this was the silent revert of #24
        _logger.warning("sandbox snapshot failed for session %s; keeping its "
                    "previous files, so this turn's writes are lost", i.session_id)
        return None
    prior = sessions.set_snapshot(i.session_id, handle)
    if prior and prior != handle:
        sandbox.backend().discard(prior)
    if cfg.get("lifecycle") == "session":
        checkpoints.save(i.session_id, i.instance, cfg)     # a version of the files, ours to keep
    return handle


def run_tool(i: RunToolInput) -> ToolOutcome:
    """Execute one tool and answer its `agent.tool_use`.

    `maximum_attempts=1` in the retry policy, and idempotent here anyway: if a
    result is already logged the command already ran, and running it again is
    the double execution the whole design is arranged to avoid.
    """
    done = log.result_for(i.session_id, i.tool_use_event_id)
    if done:
        return ToolOutcome(i.tool_use_event_id, bool((done["payload"] or {}).get("is_error")))

    use = log.get(i.tool_use_event_id)
    if use is None:
        raise KeyError(i.tool_use_event_id)
    p = use["payload"] or {}
    s = sessions.get(i.session_id)

    # The gate is enforced here, not only decided upstream. A call the policy
    # denied, or one still waiting on a human, must not run because a scheduling
    # bug routed it here -- the side effect is the thing being prevented.
    permission = p.get("evaluated_permission", gate.ALLOW_P)
    if permission == gate.DENY_P:
        return _refuse(i, p, "denied by policy")
    if permission == gate.ASK_P:
        answer = gate.confirmations(log.read(i.session_id)).get(i.tool_use_event_id)
        if answer is None:
            raise client.NotConfirmed(f"{i.tool_use_event_id} is still awaiting confirmation")
        if answer.get("result") != "approve":
            return _refuse(i, p, answer.get("deny_message") or "denied by the user")
    with heartbeating():
        res = registry_for(i.instance, (s or {}).get("agent_snapshot")).run(
            p["name"], p.get("input") or {})
    # one chokepoint, so every tool is bounded rather than each tool bounding
    # itself -- and it happens before the append, which is the whole point
    text, original = tools_mod.cap(res.text)
    extra = {"truncated": True, "original_bytes": original} if original else {}
    _emit(i.session_id, i.thread_id)(
        "agent.tool_result", tool_use_id=i.tool_use_event_id, call_id=p.get("call_id"),
        is_error=res.is_error, content=[{"type": "text", "text": text}], **extra)
    return ToolOutcome(i.tool_use_event_id, res.is_error)


def reduce_context(i: ReduceInput) -> ReductionResult:
    """Reclaim context, cheapest first: clear old tool results (free), and only
    summarise if that was not enough.

    Keyed, because the summarising tier is a model call. Clearing is naturally
    idempotent -- an already-cleared result is skipped -- but paying twice to
    summarise the same head is exactly the waste this key exists to prevent.
    """
    prior = log.model_request_by_key(i.session_id, i.idempotency_key)
    if prior:
        return ReductionResult("summarised", (prior["payload"] or {}).get("folded_events", 0))

    s = sessions.get(i.session_id)
    events = log.read(i.session_id)
    emit = _emit(i.session_id, i.thread_id)
    cleared = compact.clear_results(events=events, emit=emit)
    if cleared:
        return ReductionResult("cleared", cleared)

    mark = compact.compact(agent=s["agent_snapshot"], events=events,
                           emit=_keyed(emit, i.idempotency_key))
    if mark is None:
        return ReductionResult("nothing_to_do", 0)
    return ReductionResult("summarised", (mark["payload"] or {}).get("folded_events", 0))


def close_dangling(i: TurnInput) -> int:
    """Answer every unanswered `agent.tool_use` with a synthetic error result.

    At-most-once, never re-running the tool: the side effects already happened,
    and the agent is better placed than we are to decide whether to retry --
    which is what the reference itself does for a denied call. Runs before
    anything steps again, because a step on an unclosed log builds an invalid
    request and fails in a way that looks like a model error.

    A call held at the gate is skipped. It has no result because nobody has
    answered it yet, which is a *pause*, not a dangling call -- and closing it
    here would answer the human's question on their behalf, with "interrupted",
    before their confirmation had even been applied. That is exactly what
    happened the first time this ran ahead of `apply_input`.
    """
    emit = _emit(i.session_id, i.thread_id)
    events = log.read(i.session_id)
    held = set(gate.awaiting(events)) | set(gate.answered(events))
    n = 0
    for e in log.unanswered_tool_uses(i.session_id):
        if e["id"] in held:
            continue
        emit("agent.tool_result", tool_use_id=e["id"],
             call_id=(e["payload"] or {}).get("call_id"), is_error=True,
             content=[{"type": "text", "text": "interrupted: worker restarted"}])
        n += 1
    return n


def close_turn(i: CloseTurnInput) -> Usage:
    """End the turn: thread idle, usage, session idle.

    The sandbox is not this activity's business. `close_sandbox` runs first,
    from the workflow, because the workflow is what knows whether a sandbox was
    ever started -- a turn that only talked has none to close.

    `claim_interrupt` marks a queued `user.interrupt` processed first. Marking
    it is what places it in the log in order, and its position is what tells a
    reader which turn it ended.
    """
    emit = _emit(i.session_id, i.thread_id)

    if i.claim_interrupt:
        q = log.pending(i.session_id)
        if q and q[0]["type"] == "user.interrupt":
            log.mark_processed(q[0]["id"], i.session_id, i.thread_id)
    thread = sessions.thread(i.thread_id)
    if thread and thread["status"] != "running":
        return Usage(**(sessions.get(i.session_id)["usage"] or {}))
    agent = (thread or {}).get("agent_snapshot") or {}
    totals = _totals(i.session_id)
    sessions.set_thread_status(i.thread_id, "idle")
    emit("session.thread_status_idle", agent_name=agent.get("name"),
         session_thread_id=i.thread_id, stop_reason=i.stop_reason)
    # usage follows EVERY thread idle; the session bracket closes only when the
    # last thread goes quiet. Verified: a live multiagent session emitted usage
    # after the child idled, and status_idle only after the coordinator did too.
    emit("session.usage", usage=totals)
    if sessions.end_session(i.session_id, i.thread_id):
        emit("session.status_idle", stop_reason=i.stop_reason)
    return Usage(**totals)


def fail_turn(i: FailTurnInput) -> None:
    """End the session on an unrecoverable error. Terminal: nothing resurrects
    a terminated session, which matches the reference."""
    s = sessions.get(i.session_id)
    if s and s["status"] == "terminated":
        return
    emit = _emit(i.session_id, i.thread_id)
    emit("session.error", error={"type": i.error_type, "message": i.message[:500],
                                 "retry_status": {"type": i.retry_status}})
    sessions.set_thread_status(i.thread_id, "terminated")
    emit("session.thread_status_terminated", session_thread_id=i.thread_id)
    emit("session.status_terminated")
    sessions.set_status(i.session_id, "terminated")


# ---- helpers ----------------------------------------------------------------

def _keyed(emit, key: str):
    """Tag the summariser's span with the key, so the paid tier is recoverable
    the same way a model request is."""
    def e(t, **p):
        if t == "span.model_request_end":
            p["idempotency_key"] = key
        return emit(t, **p)
    return e


def _messages(agent: dict, events: list[dict]) -> list[dict]:
    from projections import messages as projection
    return projection.to_messages(agent, events)


def _totals(session_id: str) -> dict:
    """Cumulative usage, recomputed from the log rather than incremented.

    The whole log, not just the spans: `active_seconds` needs the session's
    status bracket, and that is the billable runtime dimension.
    """
    from projections import cost

    events = log.read(session_id)
    tin = tout = cached = written = 0
    for e in events:
        if e["type"] != "span.model_request_end":
            continue
        u = (e["payload"] or {}).get("model_usage") or {}
        tin += u.get("input_tokens", 0)
        tout += u.get("output_tokens", 0)
        cached += u.get("cached_input_tokens", 0)
        written += u.get("cache_write_input_tokens", 0)
    totals = {"input_tokens": tin, "output_tokens": tout,
              "cache_read_input_tokens": cached,
              "cache_write_input_tokens": written,
              "active_seconds": float(cost.active_seconds(events)),
              "list_cost": cost.as_money(cost.list_cost(events))}
    sessions.set_usage(session_id, totals)
    return totals
