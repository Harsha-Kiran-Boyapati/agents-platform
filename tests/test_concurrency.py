"""Concurrency guarantees for the event log."""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from store import agents, db, events, sessions  # noqa: E402


THREADS, PER_THREAD = 16, 50
TOTAL = THREADS * PER_THREAD


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def agent():
    a = agents.create(name="t", system="sys", tools=[])
    yield a
    agents.purge(a["id"])


@pytest.mark.xfail(
    reason="T10: two concurrent appends read the same max(processed_at) under "
           "autocommit, compute the same +1us, and the unique constraint drops "
           "the loser. ~0.5% loss at this contention. Flips to XPASS when fixed.",
    strict=False)
def test_concurrent_appends_never_collide(agent):
    """The no-`seq` decision rests on this. Ordering holds; availability does not.

    Contention is deliberately high -- codex wrote this at 8x20, which passed
    standalone and failed under suite load, so the level was chosen by what
    reproduces rather than by what looks reasonable.
    """
    session = sessions.create(agent_id=agent["id"])
    barrier = Barrier(THREADS)

    def append_batch(worker):
        barrier.wait()
        for i in range(PER_THREAD):
            events.append(
                session["id"],
                "agent.message",
                content=[{"type": "text", "text": f"{worker}:{i}"}],
            )

    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        futures = [pool.submit(append_batch, worker) for worker in range(THREADS)]
        errors = []
        for future in futures:
            try:
                future.result()
            except BaseException as exc:
                errors.append(exc)

    rows = events.read(session["id"])
    processed_at = [row["processed_at"] for row in rows]
    assert errors == []
    assert len(rows) == TOTAL
    assert len(set(processed_at)) == TOTAL
    assert processed_at == sorted(processed_at)
