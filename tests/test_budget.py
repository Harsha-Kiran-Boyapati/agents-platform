"""Session budget conformance tests."""
import os
import sys
from decimal import Decimal

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.server import app  # noqa: E402
from projections import cost  # noqa: E402
from store import agents, db, events, sessions  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def agent():
    a = agents.create(name="budget-test", system="sys", tools=[])
    yield a
    agents.purge(a["id"])


def test_the_budget_shape_round_trips(client, agent):
    budget = {"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}}
    created = client.post("/v1/sessions", json={"agent": agent["id"], "budget": budget})
    assert created.status_code == 201
    sid = created.json()["id"]

    fetched = client.get(f"/v1/sessions/{sid}")
    assert fetched.status_code == 200
    assert fetched.json()["budget"] == budget


def test_a_ceiling_is_minor_units():
    budget = {"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}}
    assert cost.ceiling(budget) == Decimal("25")
    assert cost.ceiling(None) is None
    assert cost.ceiling({}) is None


def test_exceeded_is_false_below_the_ceiling_and_true_at_it(agent):
    session = sessions.create(agent_id=agent["id"])
    event = events.append(session["id"], "span.model_request_end",
                          model_usage={"cost": "0.10"})
    budget_2500 = {"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}}
    budget_5 = {"type": "limit", "max_list_cost": {"amount": "5", "currency": "USD"}}
    assert cost.exceeded([event], budget_2500) is False
    assert cost.exceeded([event], budget_5) is True


def test_a_malformed_budget_is_a_400(client, agent):
    malformed = [
        "budget",
        {"max_list_cost": {}},
        {"max_list_cost": {"amount": 25.0}},
        {"max_list_cost": {"amount": "-1"}},
        {"max_list_cost": {"amount": "25", "currency": "EUR"}},
    ]
    for budget in malformed:
        response = client.post("/v1/sessions", json={"agent": agent["id"], "budget": budget})
        assert response.status_code == 400


def test_a_budget_can_be_changed_on_an_idle_session(client, agent):
    created = client.post("/v1/sessions", json={"agent": agent["id"]})
    sid = created.json()["id"]
    budget = {"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}}

    updated = client.post(f"/v1/sessions/{sid}", json={"budget": budget})
    assert updated.status_code == 200
    assert updated.json()["budget"] == budget
    event_types = [event["type"] for event in
                   client.get(f"/v1/sessions/{sid}/events").json()["data"]]
    assert "session.updated" in event_types


def test_no_budget_means_unbounded(agent):
    session = sessions.create(agent_id=agent["id"])
    event = events.append(session["id"], "span.model_request_end",
                          model_usage={"cost": "1000"})
    assert session["budget"] is None
    assert cost.exceeded([event], session["budget"]) is False
