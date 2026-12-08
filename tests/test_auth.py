"""One bearer token on /v1.

The existing suite runs with the token unset, which is the open path -- these
tests set it and assert the guarded one, so both stay covered.
"""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import auth                                       # noqa: E402
from api.server import app                                 # noqa: E402
from store import db                                       # noqa: E402

TOKEN = "test-token-not-a-real-secret"


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def guarded(monkeypatch):
    monkeypatch.setenv(auth.ENV_VAR, TOKEN)


def test_an_unauthenticated_request_is_401(client, guarded):
    r = client.get("/v1/sessions")
    assert r.status_code == 401
    assert r.json()["error"] == "unauthorized"
    # so a client knows what kind of credential to present
    assert r.headers["www-authenticate"] == "Bearer"


def test_the_token_lets_a_request_through(client, guarded):
    r = client.get("/v1/agents", headers={"authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200


def test_a_wrong_token_is_401(client, guarded):
    r = client.get("/v1/agents", headers={"authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_a_bare_token_without_the_scheme_is_401(client, guarded):
    """`Authorization: <token>` is a common mistake and must not work by
    accident."""
    assert client.get("/v1/sessions", headers={"authorization": TOKEN}).status_code == 401


def test_the_scheme_is_case_insensitive(client, guarded):
    """RFC 7235 says the scheme is case-insensitive, and some clients send
    `bearer`."""
    r = client.get("/v1/agents", headers={"authorization": f"bearer {TOKEN}"})
    assert r.status_code == 200


def test_writes_are_guarded_too(client, guarded):
    """A 401 on GET and an open POST would be worse than no auth at all."""
    assert client.post("/v1/agents", json={"name": "x"}).status_code == 401


def test_an_unset_token_leaves_v1_open(client, monkeypatch):
    """Local development and the test suite depend on this, and the server
    prints a warning at startup so it cannot be the deployed state by accident."""
    monkeypatch.delenv(auth.ENV_VAR, raising=False)
    assert client.get("/v1/agents").status_code == 200


def test_an_empty_token_counts_as_unset(client, monkeypatch):
    """`PLATFORM_API_TOKEN=` in a compose file must not silently guard /v1 with
    the empty string."""
    monkeypatch.setenv(auth.ENV_VAR, "   ")
    assert auth.configured_token() is None
    assert client.get("/v1/agents").status_code == 200


def test_the_ui_path_stays_public(client, guarded):
    """Static files cannot carry a token: the browser fetches them before the
    app that would attach one has loaded. Everything the app then calls is
    under /v1 and is guarded."""
    r = client.get("/")
    assert r.status_code != 401


# ---- the cookie path, for EventSource
def test_the_cookie_is_accepted_because_eventsource_cannot_send_headers(client, guarded):
    """A header-only rule would mean the UI's event stream never authenticates,
    so the transcript never updates."""
    client.cookies.set("platform_token", TOKEN)
    try:
        assert client.get("/v1/agents").status_code == 200
    finally:
        client.cookies.clear()


def test_a_wrong_cookie_is_401(client, guarded):
    client.cookies.set("platform_token", "wrong")
    try:
        assert client.get("/v1/sessions").status_code == 401
    finally:
        client.cookies.clear()


def test_the_header_wins_over_a_cookie(client, guarded):
    """A stale cookie must not defeat an explicit header -- otherwise a browser
    that logged in once can never be corrected without clearing site data."""
    client.cookies.set("platform_token", "stale")
    try:
        r = client.get("/v1/agents", headers={"authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 200
    finally:
        client.cookies.clear()
