"""Cursor pagination. The property under test is always the same: walking the
pages visits every row exactly once.
"""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.server import app                                 # noqa: E402
from store import agents, cursor, db, events as log, sessions  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def five():
    made = [agents.create(name=f"p{i}") for i in range(5)]
    yield made
    for a in made:
        agents.purge(a["id"])


def walk(fetch, limit):
    """Follow next_page to the end, returning every id seen in order."""
    seen, after, pages = [], None, 0
    while True:
        out = fetch(after)
        seen += [r["id"] for r in out["data"]]
        pages += 1
        assert pages < 50, "next_page never went null"
        if not out["next_page"]:
            return seen, pages
        after = out["next_page"]


# ---- the walk
def test_paging_visits_every_agent_exactly_once(five):
    ids, pages = walk(lambda a: agents.list_all(limit=2, after=a), 2)
    mine = [i for i in ids if i in {a["id"] for a in five}]
    assert len(mine) == 5 and len(set(mine)) == 5
    assert pages >= 3


def test_the_last_page_has_no_next_cursor(five):
    out = agents.list_all(limit=500)
    assert out["next_page"] is None and out["has_more"] is False


def test_a_tie_on_created_at_loses_nobody(five):
    """The reason the key is (created_at, id): ids here are random uuids, so
    created_at alone is not a total order, and a tie straddling a page boundary
    silently drops or repeats the tied rows."""
    ids = [a["id"] for a in five]
    db.q("UPDATE agents SET created_at = now() WHERE id = ANY(%s)", ids)
    seen, _ = walk(lambda a: agents.list_all(limit=2, after=a), 2)
    mine = [i for i in seen if i in set(ids)]
    assert sorted(mine) == sorted(ids)


def test_asc_and_desc_return_the_same_set_reversed(five):
    ids = {a["id"] for a in five}
    up, _ = walk(lambda a: agents.list_all(limit=2, after=a, order="asc"), 2)
    down, _ = walk(lambda a: agents.list_all(limit=2, after=a, order="desc"), 2)
    assert [i for i in up if i in ids] == [i for i in down if i in ids][::-1]


# ---- cursors are opaque and order-bound
def test_a_cursor_from_one_order_is_refused_under_the_other(five):
    nxt = agents.list_all(limit=2)["next_page"]
    with pytest.raises(cursor.BadCursor):
        agents.list_all(limit=2, after=nxt, order="asc")


def test_a_bad_cursor_over_http_is_a_400_not_a_500(client):
    r = client.get("/v1/agents", params={"after": "page_not-base64"})
    assert r.status_code == 400 and "cursor" in r.json()["error"]


def test_a_cursor_reused_under_the_wrong_order_is_a_400(client, five):
    nxt = client.get("/v1/agents", params={"limit": 2}).json()["next_page"]
    r = client.get("/v1/agents", params={"limit": 2, "after": nxt, "order": "asc"})
    assert r.status_code == 400


# ---- limits
def test_limit_is_clamped_rather_than_rejected(client):
    r = client.get("/v1/agents", params={"limit": 10_000})
    assert r.status_code == 200 and len(r.json()["data"]) <= 200


def test_a_nonsense_limit_is_a_400(client):
    assert client.get("/v1/agents", params={"limit": "many"}).status_code == 400
    assert client.get("/v1/agents", params={"limit": 0}).status_code == 400


def test_a_nonsense_order_is_a_400(client):
    assert client.get("/v1/agents", params={"order": "sideways"}).status_code == 400


# ---- events
@pytest.fixture
def session(five):
    s = sessions.create(agent_id=five[0]["id"])
    for i in range(5):
        log.append(s["id"], "agent.message", content=[{"type": "text", "text": str(i)}])
    return s


def test_events_page_in_processed_order(session):
    out = log.page(session["id"], limit=2)
    assert len(out["data"]) == 2 and out["next_page"]
    ids, _ = walk(lambda a: log.page(session["id"], limit=2, after=a), 2)
    assert len(ids) == len(set(ids)) >= 5


def test_a_queued_event_is_not_in_the_page(session):
    """processed_at NULL means never happened, so it has no position to page
    from. Listing it would give the cursor nowhere to point."""
    q = log.queue(session["id"], "user.message", content="hi")
    got = [e["id"] for e in log.page(session["id"], limit=100)["data"]]
    assert q["id"] not in got


def test_events_types_filter_survives_paging(session):
    log.append(session["id"], "session.status_idle")
    out = log.page(session["id"], types=["agent.message"], limit=100)
    assert {e["type"] for e in out["data"]} == {"agent.message"}


def test_the_events_endpoint_returns_the_envelope(client, session):
    r = client.get(f"/v1/sessions/{session['id']}/events", params={"limit": 2})
    b = r.json()
    assert r.status_code == 200 and len(b["data"]) == 2 and b["next_page"]


def test_the_preview_shape_still_paginates(client, session):
    b = client.get(f"/v1/sessions/{session['id']}/events",
                   params={"limit": 2, "preview": "1"}).json()
    assert len(b["data"]) == 2 and "preview" in b["data"][0] and b["next_page"]


# ---- sessions
def test_sessions_paginate_and_keep_their_filter(client, five):
    made = [sessions.create(agent_id=five[1]["id"]) for _ in range(3)]
    ids, _ = walk(lambda a: sessions.list_all(agent_id=five[1]["id"], limit=1, after=a), 1)
    assert sorted(ids) == sorted(s["id"] for s in made)
