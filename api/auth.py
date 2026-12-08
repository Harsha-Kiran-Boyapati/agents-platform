"""Who is calling, and whose resource is it (ADR-0013).

The configured token is the admin: the old single credential, which sees and
does everything. Anyone else holds an invite key of their own, and what they
create is theirs. A public URL with no auth is an open tap on the provider
account; one shared token closed that for one person, and keys close it for
several.

Ownership is enforced HERE, by path, for every route that takes an id -- not
inside seventeen handlers that each have to remember. A route added later is
covered without anyone doing anything, and tests/test_ownership.py walks the
real route table to prove it. A resource that is not yours is a 404, not a 403:
what exists is not revealed.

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


# What someone with no credential at all may read: the products' definitions, so the
# platform can be explored before signing in. Never a write, never anything else.
_PUBLIC_AGENTS = re.compile(r"^/v1/agents(?:/([^/]+)(?:/versions)?)?$")
ANON_ID = "anon"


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


def _foreign(path: str, who: Principal) -> bool:
    """Is this path about a resource that exists and is someone else's?

    A resource that does not exist is not foreign: the handler answers its own
    404, and the answer is the same either way.
    """
    m = _OWNED.match(path)
    if who.admin or not m:
        return False
    table = m.group(1)                    # from the regex, never from the caller
    row = db.one(f"SELECT owner FROM {table} WHERE id = %s", m.group(2))
    return row is not None and row["owner"] != who.id


class BearerToken(BaseHTTPMiddleware):
    """Guards `/v1` only.

    The UI mount stays public: it is static files, and the browser fetching them
    has no way to carry a token before the app has loaded. Everything it then
    calls is under `/v1` and is guarded.
    """

    async def dispatch(self, request, call_next):
        if not request.url.path.startswith(PROTECTED):
            return await call_next(request)
        token = configured_token()
        if token is None:
            request.state.principal = ADMIN
            return await call_next(request)

        presented = _presented(request)
        if not presented and request.method == "GET":
            m = _PUBLIC_AGENTS.match(request.url.path)
            if m:
                from store import agents
                if m.group(1) is None or agents.is_product(m.group(1)):
                    request.state.principal = Principal(ANON_ID, False)
                    return await call_next(request)
        # constant time, so a wrong token cannot be found a character at a time
        if presented and hmac.compare_digest(presented, token):
            who = ADMIN
        else:
            row = keys.resolve(presented) if presented else None
            if row is None:
                return J({"error": "unauthorized"}, status_code=401,
                         headers={"www-authenticate": "Bearer"})
            who = Principal(row["id"], bool(row.get("admin")))
        request.state.principal = who

        if not who.admin and (request.url.path.startswith("/v1/keys")
                              or _foreign(request.url.path, who)):
            return _not_found()
        return await call_next(request)
