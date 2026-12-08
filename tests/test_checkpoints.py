"""Checkpoints: a session agent's files kept as versions, listed, downloaded, restored.

Run against the local sandbox backend, so the whole path -- tar over `execute`,
base64 chunks, the database -- is exercised for real."""
import io
import os
import sys
import tarfile

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.server import app                                   # noqa: E402
from harness import activities as act                       # noqa: E402
from harness.activities import CloseSandboxInput, TurnInput  # noqa: E402
from sandbox import local                                    # noqa: E402
from store import agents, checkpoints, db, events as log, sessions  # noqa: E402

SAVE = {"dir": "app", "exclude": ["node_modules"], "after": "echo after > after.txt"}
CFG = {"lifecycle": "session", "port": 3000, "idle_seconds": 600, "save": SAVE}


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def box():
    a = agents.create(name="saver", system="s", tools=[], sandbox=CFG)
    s = sessions.create(agent_id=a["id"])
    t = sessions.primary_thread(s["id"])
    yield s, TurnInput(s["id"], t["id"])
    row = sessions.get(s["id"])
    if row and row.get("sandbox_instance"):
        local.kill(row["sandbox_instance"])
    sessions.delete(s["id"])
    agents.purge(a["id"])


def _turn(s, inp, text, files):
    """One turn: a user message, some files written, the end-of-turn save."""
    log.append(s["id"], "user.message", content=[{"type": "text", "text": text}])
    inst = act.start_sandbox(inp)
    local.execute(inst, "mkdir -p app/node_modules/pkg && echo big > app/node_modules/pkg/x.js")
    for name, body in files.items():
        local.execute(inst, f"mkdir -p app && printf %s '{body}' > app/{name}")
    act.close_sandbox(CloseSandboxInput(s["id"], inst))
    return inst


def _names(data):
    with tarfile.open(fileobj=io.BytesIO(bytes(data)), mode="r:gz") as t:
        return sorted(m.name.lstrip("./") for m in t.getmembers() if m.isfile())


def test_a_turn_that_changed_files_makes_a_version_and_an_idle_one_does_not(box):
    s, inp = box
    _turn(s, inp, "make a list", {"a.txt": "one"})
    _turn(s, inp, "just chatting", {})                       # same files again
    versions = checkpoints.list_for(s["id"])
    assert [v["seq"] for v in versions] == [1]
    assert versions[0]["label"] == "make a list"
    _turn(s, inp, "add a title", {"b.txt": "two"})
    versions = checkpoints.list_for(s["id"])
    assert [(v["seq"], v["label"]) for v in versions] == [(2, "add a title"), (1, "make a list")]
    assert _names(checkpoints.get(s["id"], 1)["data"]) == ["a.txt"]          # no node_modules
    assert _names(checkpoints.get(s["id"], 2)["data"]) == ["a.txt", "b.txt"]


def test_an_agent_without_save_keeps_no_versions():
    a = agents.create(name="plain", system="s", tools=[],
                      sandbox={"lifecycle": "session", "port": 3000})
    s = sessions.create(agent_id=a["id"])
    try:
        inp = TurnInput(s["id"], sessions.primary_thread(s["id"])["id"])
        inst = act.start_sandbox(inp)
        local.execute(inst, "mkdir -p app && echo x > app/a.txt")
        act.close_sandbox(CloseSandboxInput(s["id"], inst))
        assert checkpoints.list_for(s["id"]) == []
        local.kill(inst)
    finally:
        sessions.delete(s["id"]); agents.purge(a["id"])


def test_versions_can_be_listed_and_downloaded(client, box):
    s, inp = box
    _turn(s, inp, "first", {"a.txt": "one"})
    r = client.get(f"/v1/sessions/{s['id']}/checkpoints")
    assert r.status_code == 200 and r.json()["data"][0]["seq"] == 1
    assert "data" not in r.json()["data"][0]                  # the list carries no files
    d = client.get(f"/v1/sessions/{s['id']}/checkpoints/1/download")
    assert d.status_code == 200 and "attachment" in d.headers["content-disposition"]
    assert _names(d.content) == ["a.txt"]
    assert client.get(f"/v1/sessions/{s['id']}/checkpoints/9/download").status_code == 404
    assert client.get(f"/v1/sessions/{s['id']}/checkpoints/x/download").status_code == 404


def test_restoring_puts_the_files_back_and_records_that_it_did(client, box):
    s, inp = box
    inst = _turn(s, inp, "first", {"a.txt": "one"})
    _turn(s, inp, "second", {"a.txt": "changed", "b.txt": "extra"})
    r = client.post(f"/v1/sessions/{s['id']}/checkpoints/1/restore")
    assert r.status_code == 200, r.text
    assert local.execute(inst, "cat app/a.txt") == ("one", False)
    assert local.execute(inst, "ls app")[0].split() == ["a.txt", "node_modules"]   # b.txt gone, packages stay
    assert local.execute(inst, "cat after.txt")[0] == "after"                 # `after` ran
    top = checkpoints.list_for(s["id"])[0]
    assert top["label"] == "Restored version 1"


def test_restoring_needs_a_live_box_and_no_running_turn(client, box):
    s, inp = box
    inst = _turn(s, inp, "first", {"a.txt": "one"})
    sessions.set_status(s["id"], "running")
    assert client.post(f"/v1/sessions/{s['id']}/checkpoints/1/restore").status_code == 409
    sessions.set_status(s["id"], "idle")
    local.kill(inst)
    r = client.post(f"/v1/sessions/{s['id']}/checkpoints/1/restore")
    assert r.status_code == 409 and "stopped" in r.json()["error"]


@pytest.mark.parametrize("save", [
    {"dir": "/abs"}, {"dir": "../up"}, {"dir": ""}, {"dir": "app", "exclude": ["a/b"]},
    {"dir": "app", "extra": 1}, "app"])
def test_a_bad_save_config_is_refused(client, save):
    r = client.post("/v1/agents", json={"name": "x", "sandbox": {"lifecycle": "session", "save": save}})
    assert r.status_code == 400 and "save" in r.json()["error"]


def test_save_needs_the_session_lifecycle(client):
    r = client.post("/v1/agents", json={"name": "x", "sandbox": {"save": {"dir": "app"}}})
    assert r.status_code == 400


def test_with_a_bucket_the_archive_lives_there_not_in_postgres(box, monkeypatch):
    from store import blobs
    held = {}
    monkeypatch.setenv("BUCKET_NAME", "b")
    monkeypatch.setattr(blobs, "put", lambda k, d: held.__setitem__(k, d))
    monkeypatch.setattr(blobs, "get", lambda k: held[k])
    s, inp = box
    _turn(s, inp, "make a list", {"a.txt": "one"})
    row = db.one("SELECT data, blob_key FROM checkpoints WHERE session_id = %s", s["id"])
    assert row["data"] is None and row["blob_key"] in held
    assert _names(checkpoints.get(s["id"], 1)["data"]) == ["a.txt"]


def test_move_to_bucket_empties_the_column_and_keeps_the_archive(box, monkeypatch):
    from store import blobs
    s, inp = box
    _turn(s, inp, "make a list", {"a.txt": "one"})            # stored in Postgres
    held = {}
    monkeypatch.setattr(blobs, "put", lambda k, d: held.__setitem__(k, d))
    monkeypatch.setattr(blobs, "get", lambda k: held[k])
    assert checkpoints.move_to_bucket() >= 1
    assert db.one("SELECT data FROM checkpoints WHERE session_id = %s", s["id"])["data"] is None
    assert _names(checkpoints.get(s["id"], 1)["data"]) == ["a.txt"]


def test_workspace_serves_the_newest_files_without_a_version_number(box):
    s, inp = box
    c = TestClient(app)
    assert c.get(f"/v1/sessions/{s['id']}/workspace").status_code == 404      # nothing saved yet
    _turn(s, inp, "one", {"a.txt": "one"})
    _turn(s, inp, "two", {"b.txt": "two"})
    r = c.get(f"/v1/sessions/{s['id']}/workspace")
    assert r.status_code == 200 and _names(r.content) == ["a.txt", "b.txt"]
    assert c.get("/v1/sessions/sess_nope/workspace").status_code == 404
