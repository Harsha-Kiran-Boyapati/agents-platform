"""ADR-0015: the sandbox lifecycle is chosen per agent.

`turn` (the default) is what every agent had before: a box per turn. `session`
keeps the box between turns so a dev server can keep serving what the agent
built. These run on the local backend; the E2B behaviour they rely on was
verified live and is recorded in the ADR.
"""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.server import app                                   # noqa: E402
from harness import activities as act                       # noqa: E402
from harness.activities import CloseSandboxInput, TurnInput  # noqa: E402
from sandbox import local                                    # noqa: E402
from store import agents, db, sessions                       # noqa: E402
from tools import registry_for                               # noqa: E402

SERVES = {"lifecycle": "session", "port": 3000, "start": "true", "idle_seconds": 600}


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _agent(sandbox_cfg=None):
    return agents.create(name="lifecycle", system="s", tools=[], sandbox=sandbox_cfg)


@pytest.fixture
def kept():
    """A session whose agent keeps its box."""
    a = _agent(SERVES)
    s = sessions.create(agent_id=a["id"])
    yield s
    row = sessions.get(s["id"])
    if row and row.get("sandbox_instance"):
        local.kill(row["sandbox_instance"])
    sessions.delete(s["id"])
    agents.purge(a["id"])


def _turn(s):
    t = sessions.primary_thread(s["id"])
    return TurnInput(s["id"], t["id"])


# ---- the agent definition
def test_an_agent_with_no_sandbox_config_has_the_turn_lifecycle():
    a = _agent()
    try:
        assert a["sandbox"] == {}
        assert sessions.create(agent_id=a["id"])["agent_snapshot"]["sandbox"] == {}
    finally:
        agents.purge(a["id"])


@pytest.mark.parametrize("cfg, needle", [
    ({"lifecycle": "forever"}, "lifecycle"),
    ({"lifecycle": "turn", "port": 3000}, "need lifecycle"),
    ({"lifecycle": "session", "port": "3000"}, "port"),
    ({"lifecycle": "session", "idle_seconds": 5}, "idle_seconds"),
    ({"lifecycle": "session", "colour": "red"}, "unknown"),
    ({"template": ""}, "template"),
    ({"template": 7}, "template"),
])
def test_a_bad_sandbox_config_is_refused_at_the_edge(client, cfg, needle):
    r = client.post("/v1/agents", json={"name": "x", "sandbox": cfg})
    assert r.status_code == 400
    assert needle in r.json()["error"]


def test_a_sandbox_change_mints_a_version(client):
    a = client.post("/v1/agents", json={"name": "x"}).json()
    try:
        r = client.post(f"/v1/agents/{a['id']}", json={"sandbox": SERVES})
        assert r.json()["version"] == 2 and r.json()["sandbox"] == SERVES
    finally:
        agents.purge(a["id"])


# ---- tools
def test_only_an_agent_that_serves_something_gets_restart_preview():
    names = lambda agent: [d["name"] for d in registry_for("", agent).definitions()]
    assert names(None) == ["bash"]
    assert names({"sandbox": {}}) == ["bash"]
    assert names({"sandbox": {"lifecycle": "session"}}) == ["bash"]
    assert names({"sandbox": SERVES}) == ["bash", "restart_preview"]


# ---- the lifecycle
def test_a_kept_box_survives_the_end_of_a_turn_and_is_reused(kept):
    first = act.start_sandbox(_turn(kept))
    assert sessions.get(kept["id"])["sandbox_instance"] == first
    local.execute(first, "echo built > app.txt")

    handle = act.close_sandbox(CloseSandboxInput(kept["id"], first))
    assert handle                                         # files snapshotted anyway
    assert local.resume(first)                            # ...and the box kept

    again = act.start_sandbox(_turn(kept))
    assert again == first
    assert local.execute(again, "cat app.txt") == ("built", False)


def test_a_lost_box_is_started_fresh_from_the_files(kept):
    first = act.start_sandbox(_turn(kept))
    local.execute(first, "echo built > app.txt")
    act.close_sandbox(CloseSandboxInput(kept["id"], first))
    local.kill(first)                                     # the provider lost it

    again = act.start_sandbox(_turn(kept))
    assert again != first
    assert sessions.get(kept["id"])["sandbox_instance"] == again
    assert local.execute(again, "cat app.txt") == ("built", False)


def test_a_turn_agent_still_throws_its_box_away():
    a = _agent()
    s = sessions.create(agent_id=a["id"])
    try:
        inst = act.start_sandbox(_turn(s))
        act.close_sandbox(CloseSandboxInput(s["id"], inst))
        assert not local.resume(inst)
        assert sessions.get(s["id"])["sandbox_instance"] is None
    finally:
        sessions.delete(s["id"])
        agents.purge(a["id"])


def test_deleting_a_session_kills_its_kept_box(kept):
    inst = act.start_sandbox(_turn(kept))
    act.close_sandbox(CloseSandboxInput(kept["id"], inst))
    assert sessions.delete(kept["id"])
    assert not local.resume(inst)


@pytest.mark.parametrize("cfg", [{"template": "builder"},
                                 {**SERVES, "template": "builder"}])
def test_a_first_box_starts_from_the_agents_template(monkeypatch, cfg):
    seen = []
    real = local.start
    monkeypatch.setattr(local, "start",
                        lambda h, keep=False, template=None: seen.append(template) or real(h, keep))
    a = _agent(cfg)
    s = sessions.create(agent_id=a["id"])
    try:
        inst = act.start_sandbox(_turn(s))
        assert seen == ["builder"]
    finally:
        local.kill(inst)
        sessions.delete(s["id"])
        agents.purge(a["id"])


# ---- the preview endpoint
def test_preview_is_empty_until_the_box_exists_then_has_a_url(client, kept):
    r = client.get(f"/v1/sessions/{kept['id']}/preview").json()
    assert r["url"] is None and r["port"] == 3000

    act.start_sandbox(_turn(kept))
    r = client.get(f"/v1/sessions/{kept['id']}/preview").json()
    assert r["url"] == "http://localhost:3000"


def test_a_session_that_serves_nothing_has_no_preview(client):
    a = _agent()
    s = sessions.create(agent_id=a["id"])
    try:
        assert client.get(f"/v1/sessions/{s['id']}/preview").status_code == 404
    finally:
        sessions.delete(s["id"])
        agents.purge(a["id"])


def test_the_kept_instance_never_reaches_the_wire(client, kept):
    act.start_sandbox(_turn(kept))
    body = client.get(f"/v1/sessions/{kept['id']}").json()
    assert "sandbox_instance" not in body


@pytest.mark.parametrize("impl_name", ["local", "e2b"])
def test_both_backends_implement_the_keeping_verbs(impl_name):
    import importlib
    import sandbox
    impl = importlib.import_module(f"sandbox.{impl_name}")
    for name in sandbox.KEEPING:
        assert callable(getattr(impl, name, None)), f"{impl_name} lacks {name}"
