"""One thread's turn, as a workflow.

Everything here is a decision over facts an activity returned. No I/O, no
clock, no randomness -- that is the determinism contract, and it is why the
loop could move here at all: after `step()` became one model request, what was
left of `drive()` was already pure control flow.

`workflow_id = thread_id`: Temporal runs at most one workflow per id, so "one
turn per thread at a time" is a property of the id and nothing here has to
claim, fence or reclaim anything.

The unit is a *thread's* turn, not a session's, because a session's threads
run concurrently and independently -- verified against a live multiagent
session where the coordinator sat idle for two seconds while its child worked,
then woke when the child reported back. A session is `running` while any thread
is, which is why the session bracket is emitted by whichever thread arrives
first and closes it, rather than by a workflow of its own.

Single-threaded for now: every session has exactly one thread, delegation is
not wired, and `sesn_` ids stay unclaimed for the `AgentSession` entity that
would own child threads later. See docs/TEMPORAL.md.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from harness import activities as act
    from harness.activities import (CallModelInput, CloseSandboxInput, CloseTurnInput,
                                    FailTurnInput, ReduceInput, RunToolInput, TurnInput)

# Registration lives here so activities.py stays SDK-free and unit-testable
# with nothing but a database.
open_turn = activity.defn(name="open_turn")(act.open_turn)
apply_input = activity.defn(name="apply_input")(act.apply_input)
call_model = activity.defn(name="call_model")(act.call_model)
run_tool = activity.defn(name="run_tool")(act.run_tool)
gate_status = activity.defn(name="gate_status")(act.gate_status)
start_sandbox = activity.defn(name="start_sandbox")(act.start_sandbox)
close_sandbox = activity.defn(name="close_sandbox")(act.close_sandbox)
reduce_context = activity.defn(name="reduce_context")(act.reduce_context)
close_dangling = activity.defn(name="close_dangling")(act.close_dangling)
more_input = activity.defn(name="more_input")(act.more_input)
close_turn = activity.defn(name="close_turn")(act.close_turn)
fail_turn = activity.defn(name="fail_turn")(act.fail_turn)

ACTIVITIES = [open_turn, apply_input, call_model, run_tool, reduce_context,
              close_dangling, close_turn, fail_turn, gate_status,
              start_sandbox, close_sandbox, more_input]

TASK_QUEUE = "sessions"

# A backstop, not a bound. The bound is the budget: a step limit cannot tell a
# tight error loop from a legitimate twenty-step refactor, which is the same
# arbitrary-threshold mistake ADR-0007 rejects for wall clocks. This exists only
# so a session with no budget configured cannot spend forever.
RUNAWAY_STEPS = 100
MAX_COMPACTIONS = 2    # compacting twice and still overflowing is not a size problem
COMPACT_AT = 0.7       # share of the context window that triggers reduction

# A model request is worth retrying; a rejected one never is, and an overflow is
# the workflow's problem rather than the activity's -- it compacts and re-steps.
MODEL_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1.5), backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=120), maximum_attempts=3,
    non_retryable_error_types=["ModelRejected", "ProviderError", "ContextOverflow",
                               "BudgetReached"])

# Tool calls are not idempotent. One attempt, and a failure is answered in the
# conversation rather than retried behind the agent's back.
ONCE = RetryPolicy(maximum_attempts=1)
BOOKKEEPING = RetryPolicy(maximum_attempts=5)

# schedule_to_start catches the failure we found by hand: a session accepted but
# never started because every worker was busy. schedule_to_close is the turn
# deadline -- work bounded INCLUDING retries, which we had no way to express.
SHORT = dict(schedule_to_start_timeout=timedelta(seconds=30),
             start_to_close_timeout=timedelta(seconds=10),
             schedule_to_close_timeout=timedelta(minutes=2),
             retry_policy=BOOKKEEPING)
REPAIR = dict(schedule_to_start_timeout=timedelta(seconds=30),
              start_to_close_timeout=timedelta(seconds=30),
              schedule_to_close_timeout=timedelta(minutes=2),
              retry_policy=BOOKKEEPING)
MODEL = dict(schedule_to_start_timeout=timedelta(seconds=30),
             start_to_close_timeout=timedelta(seconds=120),
             schedule_to_close_timeout=timedelta(minutes=10),
             heartbeat_timeout=timedelta(seconds=30),
             retry_policy=MODEL_RETRY)
TOOL = dict(schedule_to_start_timeout=timedelta(seconds=30),
            start_to_close_timeout=timedelta(seconds=60),
            schedule_to_close_timeout=timedelta(seconds=60),
            heartbeat_timeout=timedelta(seconds=30),
            retry_policy=ONCE)
REDUCE = dict(schedule_to_start_timeout=timedelta(seconds=30),
              start_to_close_timeout=timedelta(seconds=120),
              schedule_to_close_timeout=timedelta(minutes=5),
              retry_policy=RetryPolicy(maximum_attempts=2))


def _cause(e: ActivityError) -> str:
    """The original class name. Temporal wraps an activity's exception in an
    ApplicationError whose `type` is the class it came from, which is how the
    four-way taxonomy survives the process boundary."""
    c = getattr(e, "cause", None)
    return getattr(c, "type", "") or type(c).__name__


def _message(e: ActivityError) -> str:
    """The activity's own message, not Temporal's wrapper.

    `str(ActivityError)` is the literal string "Activity task failed", which
    tells a reader nothing -- and it was what every terminal `session.error`
    carried until a test asked one of them to name a size.
    """
    c = getattr(e, "cause", None)
    return str(getattr(c, "message", None) or c or e)


def _retry_status(kind: str) -> str:
    return "terminal" if kind in ("ModelRejected", "ProviderError",
                                  "ContextOverflow") else "exhausted"


def _error_type(kind: str) -> str:
    # our account failing must never render to a user as their request being
    # rejected, so the two keep different error types all the way out. And an
    # overflow that compaction cannot fix is not a failed request at all: the
    # input does not fit, and calling it `model_request_failed` invites a retry
    # that will re-fail identically.
    return {"ProviderError": "provider_unavailable",
            "ContextOverflow": "context_overflow"}.get(kind, "model_request_failed")


@dataclass
@workflow.defn
class ThreadTurn:
    """One turn on one thread: running until the model stops asking for
    tools, the user interrupts, or the budget runs out."""

    def __init__(self) -> None:
        self._interrupted = False
        self._input_waiting = False
        self._instance = ""

    @workflow.signal
    def input_arrived(self, kind: str) -> None:
        """A doorbell, not a letter.

        The event is already durable in Postgres before this is sent, so the
        signal carries no payload and losing it loses nothing -- the backstop
        sweep finds queued input with no running workflow. A signal carrying
        the message would be a dual write with one ordering that strands it and
        another that loses it.
        """
        self._input_waiting = True
        if kind == "interrupt":
            self._interrupted = True

    @workflow.query
    def state(self) -> dict:
        return {"interrupted": self._interrupted, "input_waiting": self._input_waiting}

    @workflow.run
    async def run(self, i: TurnInput) -> str:
        s = await workflow.execute_activity(open_turn, i, **SHORT)

        # before anything steps: a step on an unclosed log builds an invalid
        # request and fails in a way that looks like a model error
        await workflow.execute_activity(close_dangling, i, **REPAIR)
        applied = await workflow.execute_activity(apply_input, i, **SHORT)
        self._interrupted = self._interrupted or applied.interrupted

        # Seeded from the log, not zero. A counter that restarts each turn can only
        # trip after a request *within* the turn, so a conversation that ends every
        # turn near the window was never compacted until it overflowed.
        tokens, compactions, stop = s.tokens, 0, "end_turn"
        requires: list[str] = []
        # The turn's sandbox, started on demand. Held here because workflow state
        # is the durable kind: an activity cannot remember it, and storing it on
        # the session would put a machine's id back on a row that owns state.
        self._instance = ""
        try:

            for n in range(RUNAWAY_STEPS):
                if self._interrupted:
                    # the reference has no interrupt-specific stop reason
                    stop = "end_turn"
                    break

                # The gate, checked before every model request rather than only
                # after one. A turn that opens with gated calls in the log is a
                # resumed pause, not new work, and this is the same code path for
                # both -- which is what stops resumption being a special case
                # that only works the first time.
                g = await workflow.execute_activity(gate_status, i, **SHORT)
                if g.answered:
                    # run_tool enforces the decision: approved runs, denied is
                    # answered with the user's own message
                    if not self._instance:
                        self._instance = await workflow.execute_activity(
                            start_sandbox, i, **SHORT)
                    await self._dispatch(i, g.answered)
                    continue
                if g.awaiting:
                    requires, stop = g.awaiting, "requires_action"
                    break
                if tokens > s.context_window * COMPACT_AT:
                    await self._reduce(i, f"pre-{n}")
                try:
                    r = await workflow.execute_activity(
                        call_model,
                        CallModelInput(i.session_id, i.thread_id, self._key(n)),
                        **MODEL)
                except ActivityError as e:
                    if _cause(e) == "ContextOverflow" and compactions < MAX_COMPACTIONS:
                        compactions += 1
                        # `nothing_to_do` means there is nothing left to fold, so
                        # the next attempt would build the same oversized request
                        # and fail the same way. Falling through to `raise` here
                        # is what stops a compact-and-retry loop that would keep
                        # paying for a request that cannot fit.
                        if (await self._reduce(i, f"of-{n}")).tier != "nothing_to_do":
                            continue
                    if _cause(e) == "BudgetReached":
                        # a stop reason, not an error: the reference lists
                        # `budget_reached` beside `end_turn`, so the turn closes
                        # normally and the session stays resumable
                        stop = "budget_reached"
                        break
                    raise
                tokens = r.input_tokens
                if not r.tool_use_event_ids:
                    stop = r.stop_reason
                    break
                # The gate again, now over the calls this request just asked
                # for. Ungated ones run; gated ones wait. Running the allowed
                # half of a mixed batch is deliberate -- they were allowed, and
                # holding them hostage to a sibling adds nothing.
                g = await workflow.execute_activity(gate_status, i, **SHORT)
                held = set(g.awaiting)
                runnable = [t for t in r.tool_use_event_ids if t not in held]
                if runnable and not self._instance:
                    self._instance = await workflow.execute_activity(
                        start_sandbox, i, **SHORT)
                outcomes = await self._dispatch(i, runnable)
                if held:
                    requires, stop = g.awaiting, "requires_action"
                    break
                if any(isinstance(o, BaseException) for o in outcomes):
                    # A tool that did not complete still owes the conversation an
                    # answer, or the message array is invalid and every later
                    # request fails. Answer it as an error and let the agent
                    # decide -- which is what the reference does for a denied
                    # call, and what makes a worker dying mid-tool a turn that
                    # finishes rather than a session that terminates.
                    await workflow.execute_activity(close_dangling, i, **REPAIR)
            else:
                stop = "max_steps_reached"
        except ActivityError as e:
            kind = _cause(e)
            await self._release(i)
            await workflow.execute_activity(fail_turn, FailTurnInput(
                i.session_id, i.thread_id, _error_type(kind), _message(e),
                _retry_status(kind)), **SHORT)
            return "error"

        await self._release(i)
        reason = {"type": stop}
        if stop == "requires_action":
            # the ids are where a client finds what to answer, so they are the
            # payload rather than a detail -- a bare `requires_action` would tell
            # a reader that something is blocked and not what
            reason["event_ids"] = requires
        await workflow.execute_activity(close_turn, CloseTurnInput(
            i.session_id, i.thread_id, reason,
            claim_interrupt=self._interrupted), **SHORT)

        # Input that is queued and unprocessed now was either sent behind an
        # interrupt or arrived mid-turn. It is durable, and nothing else will
        # start the turn that consumes it, so this turn has to hand over to one.
        # Continue-as-new rather than looping: each turn gets a fresh history
        # and run id, which is also what keeps its idempotency keys distinct.
        if await workflow.execute_activity(more_input, i, **SHORT):
            workflow.continue_as_new(i)
        return stop

    async def _release(self, i: TurnInput):
        """Snapshot and throw the machine away. Runs on every exit from the
        loop, including the failing one -- a turn that errored still wrote
        files, and abandoning the container would lose them and keep billing."""
        if not self._instance:
            return
        instance, self._instance = self._instance, ""
        await workflow.execute_activity(
            close_sandbox, CloseSandboxInput(i.session_id, instance), **REPAIR)

    async def _dispatch(self, i: TurnInput, tool_use_ids: list[str]):
        """Run tools in parallel, paired by id in the log.

        `return_exceptions`, so one tool failing does not abandon the others
        mid-flight: they have side effects and are owed an answer whatever
        happened beside them.
        """
        if not tool_use_ids:
            return []
        return await asyncio.gather(*[
            workflow.execute_activity(
                run_tool, RunToolInput(i.session_id, i.thread_id, t, self._instance),
                **TOOL)
            for t in tool_use_ids], return_exceptions=True)

    async def _reduce(self, i: TurnInput, tag: str):
        return await workflow.execute_activity(
            reduce_context,
            ReduceInput(i.session_id, i.thread_id, f"{self._run()}:reduce:{tag}"),
            **REDUCE)

    def _key(self, n: int) -> str:
        """Stable across an activity's retries, distinct across turns.

        The run id is what makes a second turn call the model again rather than
        replaying the first turn's answer; the step number is what makes a
        retry within this turn return the answer we already paid for.
        """
        return f"{self._run()}:{n}"

    def _run(self) -> str:
        info = workflow.info()
        return f"{info.workflow_id}:{info.run_id}"
