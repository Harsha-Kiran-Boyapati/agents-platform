"""Who is calling, and whose resource is it (ADR-0013).

The configured token is the admin: the old single credential, which sees and
does everything. Anyone else holds an invite key of their own (or signs in with
Google), and what they create is theirs.

The rule, which the demo chose: everyone may READ everything, signed in or not;
only the owner (or the admin) may change or delete a thing; the people -- keys --
are the admin's alone. An owner may mark an agent private, which hides it and its
sessions from everyone else. A public URL with no auth for WRITES would be an open
tap on the provider account, so those need a credential, and spending is capped.

The rule is enforced HERE, by path, for every route that takes an id -- not inside
seventeen handlers that each have to remember. A route added later is covered
without anyone doing anything, and tests/test_ownership.py walks the real route
table to prove it. Someone else's public thing is a 403 to write; a private one is
a 404, so that what exists is not revealed.

Unset means open, and the server says so loudly at startup. That keeps the test
suite and local development working without ceremony, and makes the deployed
case a configuration step rather than a code path.
"""
from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass

from starlette.middleware.base import BaseHTTPMiddleware

from store import db, keys

from ._json import J

ENV_VAR = "PLATFORM_API_TOKEN"
PROTECTED = "/v1"
COOKIE = "platform_token"


def configured_token() -> str | None:
    t = (os.environ.get(ENV_VAR) or "").strip()
    return t or None


def _presented(request) -> str:
    """The token the caller offered, from the header or the cookie.

    Two places, for one reason: `EventSource` cannot send custom headers. The
    event stream is the UI's main read path, so a header-only rule would mean the
    transcript never updates -- and putting a credential in the query string,
    the other common workaround, writes it into every access log.

    The cookie is `SameSite=Strict` and same-origin, which is what stops another
    site driving this API with the browser's own credential. It is a showcase
    gate, not a session system: a real one gets short-lived tokens and a CSRF
    token of its own.
    """
    header = request.headers.get("authorization") or ""
    scheme, _, presented = header.partition(" ")
    if scheme.lower() == "bearer" and presented.strip():
        return presented.strip()
    return request.cookies.get(COOKIE, "")


ANON_ID = "anon"          # no credential: may read, never write


@dataclass(frozen=True)
class Principal:
    id: str
    admin: bool


ADMIN = Principal(keys.ADMIN, True)

_OWNED = re.compile(r"^/v1/(agents|sessions)/([^/]+)")


def principal(request) -> Principal:
    """Who the middleware decided is calling. Admin when it did not run at all,
    which only a handler called outside the app could observe."""
    return getattr(request.state, "principal", ADMIN)


def _not_found():
    return J({"error": "not found"}, status_code=404)


def _row(path: str):
    """(owner, visibility) of what this path is about, or None if it does not exist.
    A session is as visible as the agent it runs."""
    m = _OWNED.match(path)
    if not m:
        return None
    if m.group(1) == "agents":
        r = db.one("SELECT owner, visibility FROM agents WHERE id = %s", m.group(2))
    else:
        r = db.one("""SELECT s.owner, a.visibility FROM sessions s
                      JOIN agents a ON a.id = s.agent_id WHERE s.id = %s""", m.group(2))
    return r


READ = ("GET", "HEAD")


class BearerToken(BaseHTTPMiddleware):
    """Guards `/v1` only.

    The rule is the demo's: anyone may READ anything, including without signing in;
    only an owner (or the admin) may change or delete what they made; the people --
    keys -- are the admin's alone. An owner may hide an agent, and then its sessions
    too, from everyone else. What does not exist is the handler's own 404.

    The UI mount stays public: it is static files, and the browser fetching them
    has no way to carry a token before the app has loaded.
    """

    async def dispatch(self, request, call_next):
        if not request.url.path.startswith(PROTECTED):
            return await call_next(request)
        token = configured_token()
        if token is None:
            request.state.principal = ADMIN
            return await call_next(request)

        presented = _presented(request)
        # constant time, so a wrong token cannot be found a character at a time
        if not presented:
            who = Principal(ANON_ID, False)
        elif hmac.compare_digest(presented, token):
            who = ADMIN
        else:
            row = keys.resolve(presented)
            if row is None:
                return J({"error": "unauthorized"}, status_code=401,
                         headers={"www-authenticate": "Bearer"})
            who = Principal(row["id"], bool(row.get("admin")))
        request.state.principal = who

        path, anon = request.url.path, who.id == ANON_ID
        if path == "/v1/me" or path.startswith("/v1/keys"):
            if anon:
                return J({"error": "unauthorized"}, status_code=401,
                         headers={"www-authenticate": "Bearer"})
            if path.startswith("/v1/keys") and not who.admin:
                return _not_found()
        elif request.method not in READ and anon:
            return J({"error": "unauthorized"}, status_code=401,
                     headers={"www-authenticate": "Bearer"})

        if not who.admin:
            row = _row(path)
            if row is not None and row["owner"] != who.id:
                if row["visibility"] != "public":
                    return _not_found()                       # hidden: not even revealed
                if request.method not in READ:
                    return J({"error": "forbidden: this is someone else's"}, status_code=403)
        return await call_next(request)
