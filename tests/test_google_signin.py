"""Sign in with Google (docs/adr/0014).

Google proves who someone is; the admin's invite decides whether they may spend.
What is checked here is the part that is easy to get subtly wrong:

  * an invited email gets in, and anyone else -- including a real, verified
    Google account -- does not;
  * the credential the browser ends up holding is ours, hashed at rest, and dies
    with the invite;
  * Google's token is only believed for THIS app (audience) and only when the
    address is verified;
  * a Google login is still bound by everything an invite key is: ownership,
    the per-person cap, and a ceiling over all guests together.

Google itself is faked at one seam (`signin._verify`), because the real one needs
a network and a live token. A separate test checks that seam passes our client id.
"""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import auth, signin                              # noqa: E402
from api.server import app                                # noqa: E402
from harness import activities as act                     # noqa: E402
from harness import client as client_mod                  # noqa: E402
from harness.client import Reply                          # noqa: E402
from store import agents, db, events as log, keys, sessions  # noqa: E402

ADMIN = "admin-token-not-a-real-secret"
CLIENT_ID = "1234-test.apps.googleusercontent.com"
import itertools                                           # noqa: E402

_requests = itertools.count()
COST = {"currency": "USD", "input_tokens": 1, "output_tokens": 1}


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv(auth.ENV_VAR, ADMIN)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def made():
    ids = {"agents": [], "keys": []}
    yield ids
    for a in ids["agents"]:
        agents.purge(a)
    for k in ids["keys"]:
        db.q("DELETE FROM api_keys WHERE id = %s", k)


@pytest.fixture
def google(monkeypatch):
    """A Google that vouches for whatever the test says it does."""
    vouched = {}

    def fake(credential, audience):
        assert audience == CLIENT_ID, "Google was asked about the wrong app"
        if credential not in vouched:
            raise ValueError("Token used too late / invalid signature")
        return vouched[credential]
    monkeypatch.setattr(signin, "_verify", fake)

    def issue(email, verified=True):
        cred = f"credential-{len(vouched)}"
        vouched[cred] = {"email": email, "email_verified": verified, "aud": CLIENT_ID,
                         "iss": "https://accounts.google.com"}
        return cred
    return issue


def bearer(token):
    return {"authorization": f"Bearer {token}"}


def invite(client, made, email, **body):
    r = client.post("/v1/keys", json={"email": email, **body}, headers=bearer(ADMIN))
    assert r.status_code == 201, r.text
    made["keys"].append(r.json()["id"])
    return r.json()


def sign_in(client, google, email, **kw):
    return client.post("/auth/google", json={"credential": google(email, **kw)})


def make_agent(client, made, token):
    r = client.post("/v1/agents", json={"name": "a"}, headers=bearer(token))
    assert r.status_code == 201, r.text
    made["agents"].append(r.json()["id"])
    return r.json()["id"]


def make_session(client, made, token):
    r = client.post("/v1/sessions", json={"agent": make_agent(client, made, token)},
                    headers=bearer(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def spend(sid, cost):
    log.append(sid, "span.model_request_end", model_usage={"cost": cost, **COST})


def ask(sid, monkeypatch):
    """The next model request of a session, as the loop would make it."""
    log.queue(sid, "user.message", content=[{"type": "text", "text": "hi"}])
    monkeypatch.setattr("harness.activities.client.call", lambda *a, **k: Reply(text="ok"))
    # a fresh key each time: a repeated one is a retry, answered from the log without
    # a model request -- and without reaching the checks under test
    key = f"k-{next(_requests)}"
    return act.call_model(act.CallModelInput(sid, sessions.primary_thread(sid)["id"], key))


# ---- inviting by email
def test_an_invite_by_email_has_no_secret_and_is_stored_lowercase(client, made):
    k = invite(client, made, "  Alice@Example.COM ")
    assert "key" not in k, "an email invite must not mint a secret nobody asked for"
    assert k["email"] == "alice@example.com" and k["label"] == "alice@example.com"
    assert k["spend_cap_cents"] == keys.default_cap_cents()


def test_an_email_can_be_invited_once_until_it_is_revoked(client, made):
    first = invite(client, made, "alice@example.com")
    again = client.post("/v1/keys", json={"email": "ALICE@example.com"}, headers=bearer(ADMIN))
    assert again.status_code == 409
    client.post(f"/v1/keys/{first['id']}/revoke", headers=bearer(ADMIN))
    invite(client, made, "alice@example.com")           # allowed again


def test_a_bad_email_is_refused(client):
    for bad in ("nope", "", 5, "a" * 300 + "@x.com"):
        r = client.post("/v1/keys", json={"email": bad, "label": "x"}, headers=bearer(ADMIN))
        assert r.status_code == 400, bad


def test_only_the_admin_can_invite(client, made):
    k = invite(client, made, "alice@example.com")
    assert k["id"]
    r = client.post("/v1/keys", json={"email": "bob@example.com"})
    assert r.status_code == 401


# ---- signing in
def test_an_invited_person_signs_in_and_what_they_create_is_theirs(client, made, google):
    invite(client, made, "alice@example.com", label="Alice")
    r = sign_in(client, google, "alice@example.com")
    assert r.status_code == 200 and r.json() == {"label": "Alice", "email": "alice@example.com",
                                                 "admin": False}
    # the cookie alone is the credential: no header
    assert client.get("/v1/agents").status_code == 200
    mine = client.post("/v1/agents", json={"name": "alices"})
    assert mine.status_code == 201
    made["agents"].append(mine.json()["id"])
    row = db.one("SELECT owner FROM agents WHERE id = %s", mine.json()["id"])
    assert row["owner"].startswith("key_") and row["owner"] != "admin"


def test_the_login_cookie_cannot_be_read_by_scripts_or_sent_by_other_sites(client, made, google):
    invite(client, made, "alice@example.com")
    c = sign_in(client, google, "alice@example.com").headers["set-cookie"].lower()
    assert "httponly" in c and "samesite=strict" in c and "path=/" in c
    assert f"max-age={keys.LOGIN_DAYS * 86400}" in c
    assert "secure" not in c                              # plain http, as in local dev


def test_behind_https_the_cookie_is_secure(client, made, google):
    invite(client, made, "alice@example.com")
    r = client.post("/auth/google", json={"credential": google("alice@example.com")},
                    headers={"x-forwarded-proto": "https"})
    assert "secure" in r.headers["set-cookie"].lower()


def test_email_is_matched_without_regard_to_case(client, made, google):
    invite(client, made, "Alice@Example.com")
    assert sign_in(client, google, "ALICE@example.COM").status_code == 200


def test_a_google_account_nobody_invited_gets_nothing(client, made, google):
    r = sign_in(client, google, "stranger@example.com")
    assert r.status_code == 403
    assert r.json()["error"] == "not_invited" and r.json()["email"] == "stranger@example.com"
    assert "set-cookie" not in r.headers
    assert client.get("/v1/me").status_code == 401


def test_an_unverified_email_is_not_believed(client, made, google):
    invite(client, made, "alice@example.com")
    r = sign_in(client, google, "alice@example.com", verified=False)
    assert r.status_code == 401 and "set-cookie" not in r.headers


def test_a_credential_google_rejects_gets_nothing(client, made, google):
    invite(client, made, "alice@example.com")
    r = client.post("/auth/google", json={"credential": "forged"})
    assert r.status_code == 401 and "set-cookie" not in r.headers


def test_a_malformed_request_is_a_400_not_a_crash(client):
    for body in ({}, {"credential": ""}, {"credential": 5}, {"credential": None}):
        assert client.post("/auth/google", json=body).status_code == 400, body
    assert client.post("/auth/google", content=b"not json").status_code == 400


def test_without_a_client_id_google_sign_in_does_not_exist(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    assert client.post("/auth/google", json={"credential": "x"}).status_code == 404
    assert client.get("/auth/config").json() == {"google_client_id": None}


def test_the_login_page_can_learn_the_client_id_without_a_token(client):
    r = client.get("/auth/config")
    assert r.status_code == 200 and r.json() == {"google_client_id": CLIENT_ID}


def test_google_is_asked_about_this_app_and_no_other(monkeypatch):
    """The seam passes our client id as the audience. Google's library then rejects a
    token minted for another app, which is what stops someone signing in here with a
    token a different site got from them."""
    import google.oauth2.id_token as idt
    seen = {}
    monkeypatch.setattr(idt, "verify_oauth2_token",
                        lambda cred, request, aud: seen.update(cred=cred, aud=aud) or {"email": "a@b.c"})
    signin._verify("the-credential", "my-client-id")
    assert seen == {"cred": "the-credential", "aud": "my-client-id"}


# ---- the credential we hand out
def test_a_login_is_stored_only_as_a_hash(client, made, google):
    k = invite(client, made, "alice@example.com")
    sign_in(client, google, "alice@example.com")
    secret = client.cookies.get(auth.COOKIE)
    assert secret and secret.startswith(keys.LOGIN_PREFIX)
    rows = db.q("SELECT * FROM logins WHERE key_id = %s", k["id"])
    assert len(rows) == 1
    assert secret not in " ".join(str(v) for v in rows[0].values())


def test_revoking_a_person_ends_every_one_of_their_logins_at_once(client, made, google):
    k = invite(client, made, "alice@example.com")
    sign_in(client, google, "alice@example.com")
    laptop = client.cookies.get(auth.COOKIE)
    client.cookies.clear()
    sign_in(client, google, "alice@example.com")
    phone = client.cookies.get(auth.COOKIE)
    assert laptop != phone
    for t in (laptop, phone):
        assert client.get("/v1/agents", headers=bearer(t)).status_code == 200
    client.cookies.clear()
    client.post(f"/v1/keys/{k['id']}/revoke", headers=bearer(ADMIN))
    for t in (laptop, phone):
        assert client.get("/v1/agents", headers=bearer(t)).status_code == 401
    assert sign_in(client, google, "alice@example.com").status_code == 403   # and no way back in


def test_a_login_expires(client, made, google):
    k = invite(client, made, "alice@example.com")
    sign_in(client, google, "alice@example.com")
    assert client.get("/v1/agents").status_code == 200
    db.q("UPDATE logins SET expires_at = now() - interval '1 minute' WHERE key_id = %s", k["id"])
    assert client.get("/v1/me").status_code == 401


def test_signing_out_ends_that_login_and_clears_the_cookie(client, made, google):
    invite(client, made, "alice@example.com")
    sign_in(client, google, "alice@example.com")
    secret = client.cookies.get(auth.COOKIE)
    r = client.post("/auth/logout")
    assert r.status_code == 200
    assert client.get("/v1/agents", headers=bearer(secret)).status_code == 401, \
        "signing out must end the login on the server, not only forget it in the browser"


def test_expired_logins_are_swept_when_someone_next_signs_in(client, made, google):
    k = invite(client, made, "alice@example.com")
    sign_in(client, google, "alice@example.com")
    db.q("UPDATE logins SET expires_at = now() - interval '1 day' WHERE key_id = %s", k["id"])
    sign_in(client, google, "alice@example.com")
    assert db.one("SELECT count(*) AS n FROM logins WHERE key_id = %s", k["id"])["n"] == 1


def test_a_made_up_login_token_is_just_unauthorized(client):
    assert client.get("/v1/agents", headers=bearer(keys.LOGIN_PREFIX + "x" * 43)).status_code == 401


def test_two_people_signed_in_with_google_can_read_but_not_change_each_others_sessions(client, made, google):
    invite(client, made, "alice@example.com")
    invite(client, made, "bob@example.com")
    sign_in(client, google, "alice@example.com")
    alice = client.cookies.get(auth.COOKIE)
    client.cookies.clear()
    sign_in(client, google, "bob@example.com")
    bob = client.cookies.get(auth.COOKIE)
    client.cookies.clear()
    sid = make_session(client, made, alice)
    assert client.get(f"/v1/sessions/{sid}", headers=bearer(bob)).status_code == 200      # readable
    assert client.post(f"/v1/sessions/{sid}", json={"title": "mine now"},
                       headers=bearer(bob)).status_code == 403                             # not editable
    assert client.post(f"/v1/sessions/{sid}", json={"title": "ok"},
                       headers=bearer(alice)).status_code == 200


# ---- a Google login is still bound by the cap, and by a ceiling over everyone
def test_a_google_person_is_held_to_their_own_cap(client, made, google, monkeypatch):
    invite(client, made, "alice@example.com", spend_cap_cents=1)
    sign_in(client, google, "alice@example.com")
    alice = client.cookies.get(auth.COOKIE)
    client.cookies.clear()
    sid = make_session(client, made, alice)
    spend(sid, "0.02")
    with pytest.raises(client_mod.BudgetReached):
        ask(sid, monkeypatch)


def test_guests_together_cannot_spend_past_the_platform_ceiling(client, made, monkeypatch):
    """Each is well under their own cap, and together over the ceiling. Without a
    ceiling, the cap is per person and people are free to make."""
    monkeypatch.setenv("PLATFORM_TOTAL_CAP_CENTS", "3")
    a, b = invite(client, made, "a@example.com", spend_cap_cents=100), \
        invite(client, made, "b@example.com", spend_cap_cents=100)
    sa = make_session(client, made, ADMIN)
    db.q("UPDATE sessions SET owner = %s WHERE id = %s", a["id"], sa)
    sb = make_session(client, made, ADMIN)
    db.q("UPDATE sessions SET owner = %s WHERE id = %s", b["id"], sb)
    spend(sa, "0.02")
    assert ask(sb, monkeypatch).stop_reason == "end_turn"       # 2 of 3 cents: still open
    spend(sb, "0.02")                                            # 4 of 3 cents, nobody at 100
    with pytest.raises(client_mod.BudgetReached) as e:
        ask(sb, monkeypatch)
    assert "guests" in str(e.value)


def test_the_ceiling_does_not_apply_to_the_admin(client, made, monkeypatch):
    monkeypatch.setenv("PLATFORM_TOTAL_CAP_CENTS", "1")
    k = invite(client, made, "a@example.com")
    s = make_session(client, made, ADMIN)
    db.q("UPDATE sessions SET owner = %s WHERE id = %s", k["id"], s)
    spend(s, "5")
    admin_sid = make_session(client, made, ADMIN)
    assert ask(admin_sid, monkeypatch).stop_reason == "end_turn"


def test_with_no_ceiling_configured_there_is_none(client, made, monkeypatch):
    monkeypatch.delenv("PLATFORM_TOTAL_CAP_CENTS", raising=False)
    k = invite(client, made, "a@example.com", spend_cap_cents=100000)
    s = make_session(client, made, ADMIN)
    db.q("UPDATE sessions SET owner = %s WHERE id = %s", k["id"], s)
    spend(s, "5")
    assert ask(s, monkeypatch).stop_reason == "end_turn"


def test_the_ceiling_remembers_what_deleted_sessions_spent(client, made, google, monkeypatch):
    monkeypatch.setenv("PLATFORM_TOTAL_CAP_CENTS", "3")
    invite(client, made, "a@example.com", spend_cap_cents=100)
    sign_in(client, google, "a@example.com")
    t = client.cookies.get(auth.COOKIE)
    client.cookies.clear()
    gone = make_session(client, made, t)
    spend(gone, "0.05")
    assert client.delete(f"/v1/sessions/{gone}", headers=bearer(t)).status_code in (200, 204)
    other = make_session(client, made, t)
    with pytest.raises(client_mod.BudgetReached):
        ask(other, monkeypatch)


# ---- the admin signs in with Google too (no pasted token needed)
@pytest.fixture
def admins(monkeypatch):
    def set_(value):
        monkeypatch.setenv("PLATFORM_ADMIN_EMAILS", value)
    return set_


def admin_login(client, google, email="boss@example.com"):
    r = sign_in(client, google, email)
    assert r.status_code == 200, r.text
    return client.cookies.get(auth.COOKIE)


def test_an_admin_email_signs_in_as_the_admin(client, made, google, admins):
    admins("boss@example.com")
    r = sign_in(client, google, "boss@example.com")
    assert r.status_code == 200 and r.json()["admin"] is True
    assert client.get("/v1/me").json()["admin"] is True
    assert client.get("/v1/keys").status_code == 200        # the admin-only surface
    mine = client.post("/v1/agents", json={"name": "bosses"})
    made["agents"].append(mine.json()["id"])
    assert db.one("SELECT owner FROM agents WHERE id = %s", mine.json()["id"])["owner"] == "admin"


def test_the_admin_sees_what_guests_made_and_a_guest_does_not_see_the_admin(client, made, google, admins):
    admins("boss@example.com")
    invite(client, made, "alice@example.com")
    sign_in(client, google, "alice@example.com")
    alice = client.cookies.get(auth.COOKIE)
    client.cookies.clear()
    theirs = make_session(client, made, alice)
    admin = admin_login(client, google)
    client.cookies.clear()
    assert client.get(f"/v1/sessions/{theirs}", headers=bearer(admin)).status_code == 200
    assert theirs in [s["id"] for s in client.get("/v1/sessions", headers=bearer(admin)).json()["data"]]
    # and the reverse: a guest is not the admin, and cannot reach the admin's surface
    assert client.get("/v1/me", headers=bearer(alice)).json()["admin"] is False
    assert client.get("/v1/keys", headers=bearer(alice)).status_code == 404


def test_only_listed_addresses_are_admin_and_matching_ignores_case_and_spacing(client, made, google, admins):
    admins("  Boss@Example.com , second@example.com ,, ")
    assert client.post("/auth/google", json={"credential": google("BOSS@example.COM")}).json()["admin"] is True
    client.cookies.clear()
    assert client.post("/auth/google", json={"credential": google("second@example.com")}).json()["admin"] is True
    client.cookies.clear()
    r = sign_in(client, google, "third@example.com")
    assert r.status_code == 403 and r.json()["error"] == "not_invited"


def test_with_no_admin_list_nobody_is_admin_not_even_a_blank_address(client, made, google, admins, monkeypatch):
    monkeypatch.delenv("PLATFORM_ADMIN_EMAILS", raising=False)
    assert sign_in(client, google, "boss@example.com").status_code == 403
    admins("")
    assert sign_in(client, google, "boss@example.com").status_code == 403
    assert client.post("/auth/google", json={"credential": google("")}).status_code == 401


def test_removing_an_admin_from_the_list_ends_their_login_at_once(client, made, google, admins):
    admins("boss@example.com")
    token = admin_login(client, google)
    client.cookies.clear()
    assert client.get("/v1/keys", headers=bearer(token)).status_code == 200
    admins("someone-else@example.com")              # the setting changes; no one is logged out by hand
    assert client.get("/v1/keys", headers=bearer(token)).status_code == 401


def test_an_unverified_address_is_never_admin_even_when_listed(client, made, google, admins):
    admins("boss@example.com")
    r = sign_in(client, google, "boss@example.com", verified=False)
    assert r.status_code == 401 and "set-cookie" not in r.headers


def test_admin_wins_when_the_same_address_is_also_an_invite(client, made, google, admins):
    admins("boss@example.com")
    invite(client, made, "boss@example.com", spend_cap_cents=1)
    assert sign_in(client, google, "boss@example.com").json()["admin"] is True
    assert client.get("/v1/me").json()["admin"] is True


def test_an_admin_login_is_hashed_at_rest_and_signs_out(client, made, google, admins):
    admins("boss@example.com")
    token = admin_login(client, google)
    rows = db.q("SELECT * FROM logins WHERE admin_email = %s", "boss@example.com")
    assert rows and rows[0]["key_id"] is None and token not in " ".join(str(v) for v in rows[0].values())
    client.post("/auth/logout")
    assert client.get("/v1/keys", headers=bearer(token)).status_code == 401
    db.q("DELETE FROM logins WHERE admin_email = %s", "boss@example.com")


def test_the_admin_has_no_cap_and_no_ceiling_when_signed_in_with_google(client, made, google, admins, monkeypatch):
    admins("boss@example.com")
    monkeypatch.setenv("PLATFORM_TOTAL_CAP_CENTS", "1")
    token = admin_login(client, google)
    client.cookies.clear()
    sid = make_session(client, made, token)
    spend(sid, "50")
    assert ask(sid, monkeypatch).stop_reason == "end_turn"


def test_a_pasted_admin_token_still_works_for_scripts(client, made):
    assert client.get("/v1/me", headers=bearer(ADMIN)).json()["admin"] is True


# ---- open sign-in: anyone with a Google account, $1 of usage --------------------


def test_open_signin_lets_a_stranger_in_with_the_default_cap(client, made, google, monkeypatch):
    monkeypatch.setenv("PLATFORM_OPEN_SIGNIN", "1")
    r = sign_in(client, google, "newcomer@example.com")
    assert r.status_code == 200 and r.json()["admin"] is False
    row = keys.by_email("newcomer@example.com")
    made["keys"].append(row["id"])
    assert row["spend_cap_cents"] == keys.default_cap_cents()
    assert client.get("/v1/agents").status_code == 200          # the cookie is a login
    client.cookies.clear()
    assert sign_in(client, google, "NewComer@example.com").status_code == 200   # same person
    n = db.one("SELECT count(*) AS n FROM api_keys WHERE lower(email) = 'newcomer@example.com'")["n"]
    assert n == 1


def test_open_signin_does_not_welcome_back_someone_who_was_revoked(client, made, google, monkeypatch):
    monkeypatch.setenv("PLATFORM_OPEN_SIGNIN", "1")
    k = invite(client, made, "gone@example.com")
    client.post(f"/v1/keys/{k['id']}/revoke", headers=bearer(ADMIN))
    assert sign_in(client, google, "gone@example.com").status_code == 403


def test_without_open_signin_a_stranger_is_still_refused(client, made, google, monkeypatch):
    monkeypatch.delenv("PLATFORM_OPEN_SIGNIN", raising=False)
    assert sign_in(client, google, "stranger2@example.com").status_code == 403


def test_products_are_public_and_a_guest_can_start_a_session_on_one(client, made, google, monkeypatch):
    monkeypatch.setenv("PLATFORM_OPEN_SIGNIN", "1")
    r = client.post("/v1/agents", headers=bearer(ADMIN), json={
        "name": "Shop", "model": "anthropic/claude-sonnet-5.5", "system": "secret prompt",
        "metadata": {"product": "TestShop", "slug": "testshop", "path": "/testshop", "blurb": "b"}})
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    made["agents"].append(aid)
    # no credential at all
    anon = TestClient(app).get("/auth/products")
    assert anon.status_code == 200
    mine = [p for p in anon.json()["data"] if p["id"] == aid]
    assert mine == [{"id": aid, "product": "TestShop", "slug": "testshop",
                     "path": "/testshop", "blurb": "b"}]
    assert "secret prompt" not in anon.text
    # a guest may use it, but not read or change the agent itself
    sign_in(client, google, "guest3@example.com")
    made["keys"].append(keys.by_email("guest3@example.com")["id"])
    s = client.post("/v1/sessions", json={"agent": aid})
    assert s.status_code == 201, s.text
    assert client.get(f"/v1/agents/{aid}").status_code == 200          # readable, like all of it
    assert client.post(f"/v1/agents/{aid}", json={"name": "mine"}).status_code == 403
    # an agent that is not a product cannot be started from by a guest
    other = make_agent(client, made, ADMIN)
    assert client.post("/v1/sessions", json={"agent": other}).status_code == 404


def test_without_a_credential_you_can_read_everything_public_and_change_nothing(client, made):
    r = client.post("/v1/agents", headers=bearer(ADMIN), json={
        "name": "Shop", "model": "anthropic/claude-sonnet-5.5", "system": "s",
        "metadata": {"product": "TestShop2", "slug": "ts2", "path": "/ts2", "blurb": "b"}})
    pid = r.json()["id"]
    made["agents"].append(pid)
    hidden = make_agent(client, made, ADMIN)
    anon = TestClient(app)
    assert pid in [a["id"] for a in anon.get("/v1/agents").json()["data"]]
    assert hidden in [a["id"] for a in anon.get("/v1/agents?limit=200").json()["data"]]  # public by default
    assert anon.get(f"/v1/agents/{pid}").status_code == 200
    assert anon.post("/v1/agents", json={"name": "x"}).status_code == 401   # reading only
    assert anon.get("/v1/keys").status_code == 401                          # the people are the admin's


def test_a_private_agent_and_its_sessions_are_hidden_from_everyone_but_owner_and_admin(client, made, google, monkeypatch):
    monkeypatch.setenv("PLATFORM_OPEN_SIGNIN", "1")
    sign_in(client, google, "owner@example.com")
    owner = client.cookies.get(auth.COOKIE)
    made["keys"].append(keys.by_email("owner@example.com")["id"])
    client.cookies.clear()
    aid = make_agent(client, made, owner)
    sid = client.post("/v1/sessions", json={"agent": aid}, headers=bearer(owner)).json()["id"]
    anon = TestClient(app)
    # public by default: anyone can read it
    assert anon.get(f"/v1/agents/{aid}").status_code == 200
    assert anon.get(f"/v1/sessions/{sid}").status_code == 200
    assert aid in [a["id"] for a in anon.get("/v1/agents?limit=200").json()["data"]]
    # the owner hides it
    r = client.post(f"/v1/agents/{aid}", json={"visibility": "private"}, headers=bearer(owner))
    assert r.status_code == 200 and r.json()["visibility"] == "private"
    for url in (f"/v1/agents/{aid}", f"/v1/sessions/{sid}", f"/v1/sessions/{sid}/transcript"):
        assert anon.get(url).status_code == 404, url
        assert client.get(url, headers=bearer(owner)).status_code == 200
        assert client.get(url, headers=bearer(ADMIN)).status_code == 200
    assert aid not in [a["id"] for a in anon.get("/v1/agents?limit=200").json()["data"]]
    assert sid not in [s["id"] for s in anon.get("/v1/sessions?limit=200").json()["data"]]
    assert client.post(f"/v1/agents/{aid}", json={"visibility": "sideways"},
                       headers=bearer(owner)).status_code == 400
