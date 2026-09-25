"""One shared bearer token on /v1.

Deliberately not users, not scopes, not per-consumer keys. A public URL with no
auth is an open tap on the provider account, bounded only by each session's
budget ceiling; one token closes that. Identity is a different feature and this
is not a down payment on it.

Unset means open, and the server says so loudly at startup. That keeps the test
suite and local development working without ceremony, and makes the deployed
case a configuration step rather than a code path.
"""
from __future__ import annotations

import hmac
import os

from starlette.middleware.base import BaseHTTPMiddleware

from ._json import J

ENV_VAR = "PLATFORM_API_TOKEN"
PROTECTED = "/v1"


def configured_token() -> str | None:
    t = (os.environ.get(ENV_VAR) or "").strip()
    return t or None


class BearerToken(BaseHTTPMiddleware):
    """Guards `/v1` only.

    The UI mount stays public: it is static files, and the browser fetching them
    has no way to carry a token before the app has loaded. Everything it then
    calls is under `/v1` and is guarded.
    """

    async def dispatch(self, request, call_next):
        token = configured_token()
        if token is None or not request.url.path.startswith(PROTECTED):
            return await call_next(request)

        header = request.headers.get("authorization") or ""
        scheme, _, presented = header.partition(" ")
        # constant time, so a wrong token cannot be found a character at a time
        if scheme.lower() != "bearer" or not hmac.compare_digest(presented.strip(), token):
            return J({"error": "unauthorized"}, status_code=401,
                     headers={"www-authenticate": "Bearer"})
        return await call_next(request)
