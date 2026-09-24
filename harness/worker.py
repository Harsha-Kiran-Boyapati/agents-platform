"""The Temporal worker, and the one call the API makes to start work.

This file replaces the lease. There is no claim, no heartbeat, no fencing and
no sweeper hunting expired leases: `workflow_id = thread_id` means Temporal
runs at most one period per thread, and a worker that dies loses nothing --
the workflow's history is in the cluster and another worker picks it up.

Activities here are sync functions doing blocking database and HTTP work, so
the worker needs a thread pool; that is the `activity_executor`.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import os

from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.worker import Worker

from .activities import TurnInput
from .workflows import ACTIVITIES, TASK_QUEUE, ThreadTurn

ADDRESS = os.environ.get("TEMPORAL_ADDRESS", "localhost:7233")
NAMESPACE = os.environ.get("TEMPORAL_NAMESPACE", "default")
MAX_CONCURRENT = int(os.environ.get("TEMPORAL_MAX_ACTIVITIES", "20"))

_client: Client | None = None
_lock = asyncio.Lock()

# Tests replace this to drive activities directly instead of talking to a
# cluster. Production leaves it None.
DISPATCH = None


async def client() -> Client:
    """One connection per process, made on first use so importing this module
    does not require a running cluster."""
    global _client
    async with _lock:
        if _client is None:
            _client = await Client.connect(ADDRESS, namespace=NAMESPACE)
        return _client


async def dispatch(session_id: str, thread_id: str, kind: str = "message") -> bool:
    """Ring the doorbell.

    Signal-with-start: one call that either delivers to the period already
    running or starts one and delivers the signal. There is no window between
    "is something running?" and "start it", which is the race that used to
    strand a message arriving mid-turn.

    Returns False if the cluster could not be reached. That is deliberately not
    an error for the caller: the event is already durable with `processed_at
    IS NULL`, so a failed dispatch delays work rather than losing it, and the
    backstop sweep is what eventually finds it.
    """
    if DISPATCH is not None:
        return bool(DISPATCH(session_id, thread_id, kind))
    try:
        c = await client()
        await c.start_workflow(
            ThreadTurn.run, TurnInput(session_id, thread_id),
            id=thread_id, task_queue=TASK_QUEUE,
            id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
            start_signal="input_arrived", start_signal_args=[kind])
        return True
    except Exception as e:                                    # cluster down
        print(f"[dispatch] {thread_id}: {type(e).__name__}: {e}", flush=True)
        return False


async def terminate(thread_id: str, reason: str = "session archived") -> None:
    """Archive and delete need the period to stop. Best effort: a session with
    no running period is the normal case."""
    try:
        c = await client()
        await c.get_workflow_handle(thread_id).terminate(reason)
    except Exception:
        pass


async def run_worker(stop: asyncio.Event | None = None) -> None:
    """Serve the task queue until stopped. This is the process you run."""
    c = await client()
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_CONCURRENT) as pool:
        worker = Worker(c, task_queue=TASK_QUEUE, workflows=[ThreadTurn],
                        activities=ACTIVITIES, activity_executor=pool,
                        max_concurrent_activities=MAX_CONCURRENT)
        print(f"[worker] {ADDRESS}/{NAMESPACE} queue={TASK_QUEUE}", flush=True)
        if stop is None:
            await worker.run()
        else:
            async with worker:
                await stop.wait()


if __name__ == "__main__":
    asyncio.run(run_worker())
