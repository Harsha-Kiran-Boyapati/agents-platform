"""Invite keys: who may see and spend what (docs/adr/0013).

The admin token is the old single token. Everyone else holds a key of their own,
and what they create belongs to them. Two properties matter more than the rest,
and both are tested against the app as it is rather than against a list of
routes someone remembered to write down:

  * a route that takes an id refuses another person's resource, with a 404 and
    no side effect -- walked from the real route table, so a route added later
    cannot forget the check;
  * the spend cap is enforced where the money is spent, before a model request,
    so a caller cannot opt out of it by omitting a field.
"""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import auth, limits                              # noqa: E402
from api.server import app                                # noqa: E402
from harness import activities as act                     # noqa: E402
from harness import client as client_mod                  # noqa: E402
from harness import worker                                # noqa: E402
from harness.client import Reply                          # noqa: E402
from store import agents, db, events as log, keys, sessions  # noqa: E402

ADMIN = "admin-token-not-a-real-secret"


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv(auth.ENV_VAR, ADMIN)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def made():
    """Everything a test created, removed afterwards: the log is the state, and a
    test's leftovers are not part of it."""
    ids = {"agents": [], "keys": []}
    yield ids
    for a in ids["agents"]:
        agents.purge(a)
    for k in ids["keys"]:
        db.q("DELETE FROM api_keys WHERE id = %s", k)


def bearer(token):
    return {"authorization": f"Bearer {token}"}


def new_key(client, made, label="test-person", **body):
    r = client.post("/v1/keys", json={"label": label, **body}, headers=bearer(ADMIN))
    assert r.status_code == 201, r.text
    made["keys"].append(r.json()["id"])
    return r.json()


def make_agent(client, made, token, name="a"):
    r = client.post("/v1/agents", json={"name": name}, headers=bearer(token))
    assert r.status_code == 201, r.text
    made["agents"].append(r.json()["id"])
    return r.json()["id"]


def make_session(client, token, agent_id, **extra):
    return client.post("/v1/sessions", json={"agent": agent_id, **extra}, headers=bearer(token))


# ---- keys
def test_only_the_admin_can_manage_keys(client, made):
    k = new_key(client, made)
    for method, path in (("post", "/v1/keys"), ("get", "/v1/keys"),
                         ("post", f"/v1/keys/{k['id']}"),
                         ("post", f"/v1/keys/{k['id']}/revoke")):
        r = client.request(method.upper(), path, json={"label": "x"}, headers=bearer(k["key"]))
        assert r.status_code == 404, f"{method} {path} -> {r.status_code}"


def test_a_key_is_shown_once_and_stored_only_as_a_hash(client, made):
    k = new_key(client, made)
    assert k["key"].startswith("plat_")
    listed = client.get("/v1/keys", headers=bearer(ADMIN)).json()["data"]
    mine = next(x for x in listed if x["id"] == k["id"])
    assert "key" not in mine and "key_hash" not in mine
    rows = db.q("SELECT * FROM api_keys WHERE id = %s", k["id"])
    assert k["key"] not in str(rows), "the secret is in the database"


def test_a_revoked_key_stops_working_at_once(client, made):
    k = new_key(client, made)
    assert client.get("/v1/agents", headers=bearer(k["key"])).status_code == 200
    r = client.post(f"/v1/keys/{k['id']}/revoke", headers=bearer(ADMIN))
    assert r.status_code == 200
    assert client.get("/v1/agents", headers=bearer(k["key"])).status_code == 401


def test_the_ui_cookie_carries_a_key_too(client, made):
    """EventSource cannot send headers, so the stream authenticates by cookie."""
    k = new_key(client, made)
    mine = make_agent(client, made, k["key"], "cookie-agent")
    client.cookies.set(auth.COOKIE, k["key"])
    ids = [a["id"] for a in client.get("/v1/agents").json()["data"]]
    assert mine in ids


# ---- ownership
def test_a_person_lists_what_is_public_and_their_own_but_not_a_private_agent_of_someone_else(client, made):
    alice, bob = new_key(client, made, "test-alice"), new_key(client, made, "test-bob")
    a_agent = make_agent(client, made, alice["key"], "alices")
    b_agent = make_agent(client, made, bob["key"], "bobs")
    sid = make_session(client, alice["key"], a_agent).json()["id"]

    def ids(token, path):
        return [x["id"] for x in client.get(path + "?limit=200", headers=bearer(token)).json()["data"]]
    # public by default: each sees the other's
    assert a_agent in ids(bob["key"], "/v1/agents") and b_agent in ids(alice["key"], "/v1/agents")
    assert sid in ids(bob["key"], "/v1/sessions")
    # alice hides hers: bob no longer sees the agent or its session, she and the admin still do
    client.post(f"/v1/agents/{a_agent}", json={"visibility": "private"}, headers=bearer(alice["key"]))
    assert a_agent not in ids(bob["key"], "/v1/agents") and sid not in ids(bob["key"], "/v1/sessions")
    assert a_agent in ids(alice["key"], "/v1/agents") and sid in ids(ADMIN, "/v1/sessions")


def test_the_admin_sees_everyone(client, made):
    alice = new_key(client, made, "test-alice")
    a_agent = make_agent(client, made, alice["key"])
    ids = [a["id"] for a in client.get("/v1/agents?limit=200", headers=bearer(ADMIN)).json()["data"]]
    assert a_agent in ids


def test_nobody_can_start_a_session_from_someone_elses_agent(client, made):
    alice, bob = new_key(client, made, "test-alice"), new_key(client, made, "test-bob")
    a_agent = make_agent(client, made, alice["key"])
    assert make_session(client, bob["key"], a_agent).status_code == 404


def _id_routes():
    """Every /v1 route that takes an id, from the app itself."""
    found = []
    for r in app.routes:
        path = getattr(r, "path", "")
        if path.startswith("/v1/agents/{id}") or path.startswith("/v1/sessions/{id}"):
            for m in sorted(r.methods - {"HEAD"}):
                found.append((m, path))
    return found


def _walk(client, routes, sid, aid, token, *, skip_stream):
    out = []
    for method, path in routes:
        if skip_stream and path.endswith("/stream"):
            continue          # an open stream never ends; it is a GET like the others
        url = path.replace("{id}", sid if "/sessions/" in path else aid)
        r = client.request(method, url, json={"title": "pwned", "name": "pwned", "events": []},
                           headers=bearer(token))
        out.append((method, path, r.status_code))
    return out


def test_every_route_with_an_id_lets_a_stranger_read_but_not_change_a_public_resource(client, made):
    """Walked from the route table, so a route added later is covered. Reads are
    open, everything else is a 403 -- and afterwards the resource is untouched,
    because a refusal that still deleted the session would be no refusal."""
    alice, bob = new_key(client, made, "test-alice"), new_key(client, made, "test-bob")
    a_agent = make_agent(client, made, alice["key"])
    sid = make_session(client, alice["key"], a_agent).json()["id"]
    routes = _id_routes()
    assert len(routes) >= 13, f"found only {len(routes)} id routes; the walk is not walking"

    for method, path, code in _walk(client, routes, sid, a_agent, bob["key"], skip_stream=True):
        if method == "GET":
            assert code not in (401, 403), f"{method} {path} refused a stranger a read ({code})"
        else:
            assert code == 403, f"{method} {path} gave {code} to a stranger"
    for method, path, code in _walk(client, routes, sid, a_agent, "", skip_stream=True):
        assert (code == 401) if method != "GET" else code not in (401, 403), \
            f"{method} {path} gave {code} with no credential"

    s = client.get(f"/v1/sessions/{sid}", headers=bearer(alice["key"])).json()
    assert s["archived_at"] is None and s["title"] != "pwned"
    a = client.get(f"/v1/agents/{a_agent}", headers=bearer(alice["key"])).json()
    assert a["name"] != "pwned" and a["archived_at"] is None


def test_every_route_with_an_id_hides_a_private_resource_from_a_stranger(client, made):
    alice, bob = new_key(client, made, "test-alice"), new_key(client, made, "test-bob")
    a_agent = make_agent(client, made, alice["key"])
    sid = make_session(client, alice["key"], a_agent).json()["id"]
    client.post(f"/v1/agents/{a_agent}", json={"visibility": "private"}, headers=bearer(alice["key"]))
    for token in (bob["key"], ""):
        for method, path, code in _walk(client, _id_routes(), sid, a_agent, token, skip_stream=False):
            assert code == (404 if token else 401) or code == 404, \
                f"{method} {path} gave {code} for a private resource"


def test_every_other_route_is_one_this_suite_knows_about(client):
    """A new route must be classified here, so it cannot slip in unchecked."""
    known = {("POST", "/v1/agents"), ("GET", "/v1/agents"),
             ("POST", "/v1/sessions"), ("GET", "/v1/sessions"),
             ("GET", "/v1/me"),
             ("POST", "/v1/keys"), ("GET", "/v1/keys"), ("POST", "/v1/keys/{id}"),
             ("POST", "/v1/keys/{id}/revoke")}
    unknown = []
    for r in app.routes:
        path = getattr(r, "path", "")
        if not path.startswith("/v1"):
            continue
        for m in (r.methods or set()) - {"HEAD"}:
            if path.startswith(("/v1/agents/{id}", "/v1/sessions/{id}")):
                continue
            if (m, path) not in known:
                unknown.append((m, path))
    assert not unknown, f"classify these for ownership: {unknown}"


# ---- the spend cap, enforced where the money is spent
def test_a_key_over_its_cap_cannot_make_another_model_request(client, made, monkeypatch):
    alice = new_key(client, made, "test-alice", spend_cap_cents=1)
    a_agent = make_agent(client, made, alice["key"])
    sid = make_session(client, alice["key"], a_agent).json()["id"]
    log.queue(sid, "user.message", content=[{"type": "text", "text": "hi"}])
    log.append(sid, "span.model_request_end",
               model_usage={"cost": "0.02", "currency": "USD", "input_tokens": 1,
                            "output_tokens": 1})
    monkeypatch.setattr("harness.activities.client.call",
                        lambda *a, **k: Reply(text="should never be asked"))
    tid = sessions.primary_thread(sid)["id"]
    with pytest.raises(client_mod.BudgetReached):
        act.call_model(act.CallModelInput(sid, tid, "k"))


def test_the_cap_counts_everything_a_person_has_spent_not_one_session(client, made, monkeypatch):
    """Two sessions, each under the cap alone and over it together. A per-session
    budget alone would let someone spread their spending across sessions."""
    alice = new_key(client, made, "test-alice", spend_cap_cents=3)
    a_agent = make_agent(client, made, alice["key"])
    s1 = make_session(client, alice["key"], a_agent).json()["id"]
    s2 = make_session(client, alice["key"], a_agent).json()["id"]
    cost = {"cost": "0.02", "currency": "USD", "input_tokens": 1, "output_tokens": 1}
    log.append(s1, "span.model_request_end", model_usage=cost)
    log.append(s2, "span.model_request_end", model_usage=cost)      # 4 cents together
    log.queue(s2, "user.message", content=[{"type": "text", "text": "hi"}])
    monkeypatch.setattr("harness.activities.client.call", lambda *a, **k: Reply(text="no"))
    with pytest.raises(client_mod.BudgetReached):
        act.call_model(act.CallModelInput(s2, sessions.primary_thread(s2)["id"], "k"))


def test_someone_elses_spending_does_not_count_against_you(client, made, monkeypatch):
    alice, bob = new_key(client, made, "test-alice", spend_cap_cents=1), \
        new_key(client, made, "test-bob", spend_cap_cents=1)
    a_sid = make_session(client, alice["key"], make_agent(client, made, alice["key"])).json()["id"]
    b_sid = make_session(client, bob["key"], make_agent(client, made, bob["key"])).json()["id"]
    log.append(a_sid, "span.model_request_end",
               model_usage={"cost": "0.5", "currency": "USD", "input_tokens": 1, "output_tokens": 1})
    log.queue(b_sid, "user.message", content=[{"type": "text", "text": "hi"}])
    monkeypatch.setattr("harness.activities.client.call", lambda *a, **k: Reply(text="fine"))
    r = act.call_model(act.CallModelInput(b_sid, sessions.primary_thread(b_sid)["id"], "k"))
    assert r.stop_reason == "end_turn"


def test_the_admin_has_no_cap(client, made, monkeypatch):
    sid = make_session(client, ADMIN, make_agent(client, made, ADMIN)).json()["id"]
    log.append(sid, "span.model_request_end",
               model_usage={"cost": "50", "currency": "USD", "input_tokens": 1, "output_tokens": 1})
    log.queue(sid, "user.message", content=[{"type": "text", "text": "hi"}])
    monkeypatch.setattr("harness.activities.client.call", lambda *a, **k: Reply(text="ok"))
    r = act.call_model(act.CallModelInput(sid, sessions.primary_thread(sid)["id"], "k"))
    assert r.stop_reason == "end_turn"


def test_the_default_cap_is_configurable_by_environment(client, made, monkeypatch):
    monkeypatch.setenv("PLATFORM_DEFAULT_CAP_CENTS", "250")
    assert new_key(client, made)["spend_cap_cents"] == 250


def test_a_cap_can_be_set_when_the_key_is_made_and_changed_after(client, made, monkeypatch):
    k = new_key(client, made, spend_cap_cents=1)
    assert k["spend_cap_cents"] == 1
    r = client.post(f"/v1/keys/{k['id']}", json={"spend_cap_cents": 500}, headers=bearer(ADMIN))
    assert r.status_code == 200 and r.json()["spend_cap_cents"] == 500

    # and the new cap is what is enforced: 4 cents spent was over 1, is under 500
    sid = make_session(client, k["key"], make_agent(client, made, k["key"])).json()["id"]
    log.append(sid, "span.model_request_end",
               model_usage={"cost": "0.04", "currency": "USD", "input_tokens": 1, "output_tokens": 1})
    log.queue(sid, "user.message", content=[{"type": "text", "text": "hi"}])
    monkeypatch.setattr("harness.activities.client.call", lambda *a, **kw: Reply(text="ok"))
    r = act.call_model(act.CallModelInput(sid, sessions.primary_thread(sid)["id"], "k"))
    assert r.stop_reason == "end_turn"


def test_a_bad_cap_is_refused(client, made):
    for bad in (-1, 1.5, "100", True):
        r = client.post("/v1/keys", json={"label": "x", "spend_cap_cents": bad},
                        headers=bearer(ADMIN))
        assert r.status_code == 400, bad


def test_deleting_a_session_does_not_hand_its_spending_back(client, made, monkeypatch):
    """The cap is summed from the log, and deleting a session deletes its events.
    Without folding the spend into the key first, the cap could be reset at will."""
    k = new_key(client, made, spend_cap_cents=1)
    sid = make_session(client, k["key"], make_agent(client, made, k["key"])).json()["id"]
    log.append(sid, "span.model_request_end",
               model_usage={"cost": "0.02", "currency": "USD", "input_tokens": 1, "output_tokens": 1})
    assert client.delete(f"/v1/sessions/{sid}", headers=bearer(k["key"])).status_code == 200

    sid2 = make_session(client, k["key"], make_agent(client, made, k["key"], "b")).json()["id"]
    log.queue(sid2, "user.message", content=[{"type": "text", "text": "hi"}])
    monkeypatch.setattr("harness.activities.client.call", lambda *a, **kw: Reply(text="no"))
    with pytest.raises(client_mod.BudgetReached):
        act.call_model(act.CallModelInput(sid2, sessions.primary_thread(sid2)["id"], "k"))


def test_the_admin_listing_rounds_spend_up_to_a_cent(client, made):
    """A $0.00006 request is one cent in the listing, not zero. `Decimal` floor
    division truncates toward zero, so the obvious -(-x // 1) rounded every small
    spender down to having spent nothing."""
    k = new_key(client, made, "test-spender")
    sid = make_session(client, k["key"], make_agent(client, made, k["key"])).json()["id"]
    log.append(sid, "span.model_request_end",
               model_usage={"cost": "0.0000635", "currency": "USD", "input_tokens": 1,
                            "output_tokens": 1})
    mine = next(x for x in client.get("/v1/keys", headers=bearer(ADMIN)).json()["data"]
                if x["id"] == k["id"])
    assert mine["spent_cents"] == 1


def test_a_new_key_has_a_default_cap(client, made):
    k = new_key(client, made)
    assert k["spend_cap_cents"] == keys.default_cap_cents() == 100


# ---- limits
def test_a_person_cannot_run_more_sessions_at_once_than_the_limit(client, made, monkeypatch):
    monkeypatch.setattr(worker, "DISPATCH", lambda *a, **k: True)
    monkeypatch.setattr(limits, "MAX_RUNNING", 2)
    alice = new_key(client, made, "test-alice")
    agent = make_agent(client, made, alice["key"])
    first = {"initial_events": [{"type": "user.message", "content": [{"type": "text", "text": "go"}]}]}
    assert make_session(client, alice["key"], agent, **first).status_code == 201
    assert make_session(client, alice["key"], agent, **first).status_code == 201
    r = make_session(client, alice["key"], agent, **first)
    assert r.status_code == 429
    assert "running" in r.json()["error"]


def test_a_person_cannot_create_sessions_faster_than_the_limit(client, made, monkeypatch):
    monkeypatch.setattr(limits, "MAX_PER_HOUR", 3)
    alice = new_key(client, made, "test-alice")
    agent = make_agent(client, made, alice["key"])
    codes = [make_session(client, alice["key"], agent).status_code for _ in range(4)]
    assert codes == [201, 201, 201, 429]


def test_the_admin_is_not_limited(client, made, monkeypatch):
    monkeypatch.setattr(limits, "MAX_PER_HOUR", 1)
    agent = make_agent(client, made, ADMIN)
    assert [make_session(client, ADMIN, agent).status_code for _ in range(3)] == [201] * 3


def test_a_limited_person_does_not_limit_anyone_else(client, made, monkeypatch):
    monkeypatch.setattr(limits, "MAX_PER_HOUR", 1)
    alice, bob = new_key(client, made, "test-alice"), new_key(client, made, "test-bob")
    a, b = make_agent(client, made, alice["key"]), make_agent(client, made, bob["key"])
    assert make_session(client, alice["key"], a).status_code == 201
    assert make_session(client, alice["key"], a).status_code == 429
    assert make_session(client, bob["key"], b).status_code == 201


# ---- open mode (no admin token configured) is unchanged
def test_with_no_token_configured_everything_is_still_open(monkeypatch):
    monkeypatch.delenv(auth.ENV_VAR, raising=False)
    with TestClient(app) as c:
        assert c.get("/v1/agents").status_code == 200
        assert c.get("/v1/keys").status_code in (200, 404)    # nothing to manage, nobody to be
