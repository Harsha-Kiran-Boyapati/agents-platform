"""P5: agent versions. Each test names the obligation it holds us to.

Separate file from test_platform.py on purpose -- another session is editing
that one, and a merge conflict in a test file costs more than a second import
block.
"""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.server import app                                 # noqa: E402
from store import agents, db                               # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def agent():
    a = agents.create(name="v", system="one", tools=[])
    yield a
    agents.purge(a["id"])


# ---- minting
def test_a_config_change_mints_the_next_version(agent):
    out = agents.update(agent["id"], system="two")
    assert out["version"] == 2
    assert out["system"] == "two"


def test_an_update_that_changes_nothing_mints_nothing(agent):
    """Version history is a record of what the agent WAS, not of who called the
    API. A no-op that bumped the number would drift every pinned session."""
    same = agents.update(agent["id"], system="one", tools=[])
    assert same["version"] == 1


def test_a_rename_is_not_a_config_change(agent):
    """`name` lives on the agent row, so renaming leaves the version alone --
    otherwise every typo fix would fork the config."""
    out = agents.update(agent["id"], name="renamed")
    assert out["name"] == "renamed" and out["version"] == 1


def test_an_earlier_version_is_still_readable_after_an_update(agent):
    agents.update(agent["id"], system="two")
    assert agents.get(agent["id"], 1)["system"] == "one"
    assert agents.get(agent["id"])["system"] == "two"


def test_a_model_string_normalises_on_update_too(agent):
    out = agents.update(agent["id"], model="some/other-model")
    assert out["model"] == {"id": "some/other-model"}


def test_normalisation_does_not_make_an_equal_model_look_changed(agent):
    """The string and the object are the same config. If the comparison ran
    before normalising, resending the model as a string would mint a version."""
    assert agents.update(agent["id"],
                         model="meta/muse-spark-1.3-contributor")["version"] == 1


# ---- the precondition
def test_a_stale_version_is_refused(agent):
    agents.update(agent["id"], system="two")        # now at 2
    with pytest.raises(agents.StaleVersion) as e:
        agents.update(agent["id"], version=1, system="three")
    assert e.value.actual == 2


def test_a_stale_version_over_http_is_a_409_carrying_the_current_one(client, agent):
    agents.update(agent["id"], system="two")
    r = client.post(f"/v1/agents/{agent['id']}", json={"version": 1, "system": "three"})
    assert r.status_code == 409
    assert r.json()["current_version"] == 2


def test_the_matching_version_is_accepted(client, agent):
    r = client.post(f"/v1/agents/{agent['id']}", json={"version": 1, "system": "two"})
    assert r.status_code == 200 and r.json()["version"] == 2


# ---- history
def test_versions_lists_newest_first(client, agent):
    agents.update(agent["id"], system="two")
    agents.update(agent["id"], system="three")
    r = client.get(f"/v1/agents/{agent['id']}/versions")
    assert [v["version"] for v in r.json()["data"]] == [3, 2, 1]


def test_versions_of_a_missing_agent_is_404(client):
    assert client.get("/v1/agents/agent_nope/versions").status_code == 404


# ---- archive
def test_archive_hides_the_agent_from_the_listing(client, agent):
    assert client.post(f"/v1/agents/{agent['id']}/archive").status_code == 200
    ids = [a["id"] for a in client.get("/v1/agents").json()["data"]]
    assert agent["id"] not in ids
    assert client.get(f"/v1/agents/{agent['id']}").status_code == 200


def test_archive_is_idempotent(client, agent):
    client.post(f"/v1/agents/{agent['id']}/archive")
    r = client.post(f"/v1/agents/{agent['id']}/archive")
    assert r.status_code == 200 and r.json()["archived_at"]


def test_include_archived_brings_it_back(client, agent):
    client.post(f"/v1/agents/{agent['id']}/archive")
    ids = [a["id"] for a in
           client.get("/v1/agents", params={"include_archived": "true"}).json()["data"]]
    assert agent["id"] in ids


def test_update_of_a_missing_agent_is_404(client):
    assert client.post("/v1/agents/agent_nope", json={"system": "x"}).status_code == 404
