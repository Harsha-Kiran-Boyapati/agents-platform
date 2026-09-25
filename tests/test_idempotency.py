"""Replay protection on POST /v1/sessions/{id}/events.

A client that times out cannot tell a lost request from a slow one, so it
retries. Without a key that retry queues a second copy of the user's message,
and the agent answers a question it was only asked once.
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.server import app                                 # noqa: E402
from store import agents, db, events as log, sessions       # noqa: E402

MSG = {"type": "user.message", "content": [{"type": "text", "text": "hello"}]}


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def agent():
    a = agents.create(name="idem", system="sys", tools=[])
    yield a
    agents.purge(a["id"])


@pytest.fixture
def session(agent):
    return sessions.create(agent_id=agent["id"])


def _send(client, sid, key=None, events=(MSG,)):
    headers = {"idempotency-key": key} if key else {}
    return client.post(f"/v1/sessions/{sid}/events",
                       json={"events": list(events)}, headers=headers)


def _queued(sid):
    return [e for e in log.read(sid) if e["type"] == "user.message"]


def test_a_replayed_send_creates_one_event(client, session):
    sid = session["id"]
    first = _send(client, sid, "key-abc")
    again = _send(client, sid, "key-abc")
    assert first.status_code == again.status_code == 202
    # the same event id both times, so the caller cannot tell which was the retry
    assert first.json()["data"][0]["id"] == again.json()["data"][0]["id"]
    assert len(_queued(sid)) == 1


def test_a_different_key_is_a_different_send(client, session):
    sid = session["id"]
    _send(client, sid, "key-1")
    _send(client, sid, "key-2")
    assert len(_queued(sid)) == 2


def test_no_key_means_no_protection(client, session):
    """Unkeyed sends stay exactly as they were. NULLs are distinct in the unique
    index, so two of them do not collide."""
    sid = session["id"]
    _send(client, sid)
    _send(client, sid)
    assert len(_queued(sid)) == 2


def test_the_same_key_in_another_session_is_unaffected(client, agent):
    """The key is unique per session, not globally -- two consumers picking the
    same uuid must not silently drop one another's messages."""
    a = sessions.create(agent_id=agent["id"])
    b = sessions.create(agent_id=agent["id"])
    _send(client, a["id"], "shared")
    _send(client, b["id"], "shared")
    assert len(_queued(a["id"])) == 1 and len(_queued(b["id"])) == 1


def test_a_multi_event_send_keeps_both_events(client, session):
    """One key covers the request, suffixed per event. Without the suffix the
    second row would collide with the first and vanish."""
    sid = session["id"]
    second = {"type": "user.message", "content": [{"type": "text", "text": "world"}]}
    r = _send(client, sid, "multi", events=(MSG, second))
    assert len(r.json()["data"]) == 2
    assert len(_queued(sid)) == 2
    # and replaying the whole request still adds nothing
    _send(client, sid, "multi", events=(MSG, second))
    assert len(_queued(sid)) == 2


def test_concurrent_replays_of_one_send_store_one_event(client, session):
    """The read-then-insert is a race; the unique index is what actually decides
    it. Eight simultaneous retries of the same key must leave one row."""
    sid = session["id"]
    bar = Barrier(8)

    def go(_):
        bar.wait()
        return log.queue(sid, "user.message", request_key="racy",
                         content=[{"type": "text", "text": "hi"}])["id"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(go, range(8)))
    assert len(set(ids)) == 1
    assert len(_queued(sid)) == 1


def test_an_overlong_key_is_a_400(client, session):
    r = _send(client, session["id"], "k" * 256)
    assert r.status_code == 400
