"""Routes. The API is the surface -- an SDK or CLI is something built on it."""
import contextlib
import pathlib

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import FileResponse, PlainTextResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles


class NoCacheStatic(StaticFiles):
    """Dev UI: never cached. A stale app.js looks exactly like a missing
    feature, and we wasted a round of debugging on that."""

    def file_response(self, *a, **kw):
        r = super().file_response(*a, **kw)
        r.headers["cache-control"] = "no-store"
        return r

from store import db

from . import agents, auth, checkpoints, events, keys, sessions, signin

_ROOT = pathlib.Path(__file__).parent.parent
_UI = _ROOT / "ui" / "dist"

_NO_BUILD = """The API is up; the UI is not built.

    npm --prefix ui install && npm --prefix ui run build

or `npm --prefix ui run dev` for the dev server on :5173, which proxies /v1
here. The API itself is unaffected -- every /v1 route works.
"""


_DOCS = _ROOT / "docs_dist"


def docs_routes(directory: pathlib.Path) -> list:
    """The public documentation, if it has been built.

    Mounted before the UI's catch-all, and outside the token: `BearerToken` guards
    only `/v1`, so what `deploy/build_docs.py` writes is public. A function rather
    than inline so a test can point it at a directory, and so a checkout that never
    built the docs simply has none -- the API does not depend on them.
    """
    if not (directory / "index.html").exists():
        return []
    return [Mount("/docs", StaticFiles(directory=str(directory), html=True), name="docs")]


def _unbuilt(request):
    """Mounted in place of the UI when `ui/dist` is missing.

    A raise at import time would be louder, but `api.server` is imported by the
    test suite, and the tests have no business needing a frontend build. So the
    message is served rather than thrown.
    """
    return PlainTextResponse(_NO_BUILD, status_code=503)

async def _spa(request):
    return FileResponse(_UI / "index.html", headers={"cache-control": "no-store"})


routes = [
    # outside /v1 on purpose: signing in is what you do before you have a credential
    Route("/auth/config", signin.config, methods=["GET"]),
    Route("/auth/products", signin.products, methods=["GET"]),
    Route("/auth/google", signin.google, methods=["POST"]),
    Route("/auth/logout", signin.logout, methods=["POST"]),
    Route("/v1/me", signin.me, methods=["GET"]),
    Route("/v1/agents", agents.create, methods=["POST"]),
    Route("/v1/agents", agents.list_, methods=["GET"]),
    Route("/v1/agents/{id}", agents.get, methods=["GET"]),
    Route("/v1/agents/{id}", agents.update, methods=["POST"]),
    Route("/v1/agents/{id}/versions", agents.versions, methods=["GET"]),
    Route("/v1/agents/{id}/archive", agents.archive, methods=["POST"]),
    Route("/v1/sessions", sessions.create, methods=["POST"]),
    Route("/v1/sessions", sessions.list_, methods=["GET"]),
    Route("/v1/sessions/{id}", sessions.get, methods=["GET"]),
    Route("/v1/sessions/{id}", sessions.update, methods=["POST"]),
    Route("/v1/sessions/{id}/archive", sessions.archive, methods=["POST"]),
    Route("/v1/sessions/{id}", sessions.delete, methods=["DELETE"]),
    Route("/v1/sessions/{id}/threads", sessions.threads, methods=["GET"]),
    Route("/v1/sessions/{id}/preview", sessions.preview, methods=["GET"]),
    Route("/v1/sessions/{id}/workspace", checkpoints.workspace, methods=["GET"]),
    Route("/v1/sessions/{id}/checkpoints", checkpoints.list_, methods=["GET"]),
    Route("/v1/sessions/{id}/checkpoints/{seq}/download", checkpoints.download, methods=["GET"]),
    Route("/v1/sessions/{id}/checkpoints/{seq}/restore", checkpoints.restore, methods=["POST"]),
    Route("/v1/sessions/{id}/events", events.send, methods=["POST"]),
    Route("/v1/sessions/{id}/events", events.list_, methods=["GET"]),
    Route("/v1/sessions/{id}/events/stream", events.stream, methods=["GET"]),
    Route("/v1/sessions/{id}/transcript", events.transcript, methods=["GET"]),
    Route("/v1/keys", keys.create, methods=["POST"]),
    Route("/v1/keys", keys.list_, methods=["GET"]),
    Route("/v1/keys/{id}", keys.update, methods=["POST"]),
    Route("/v1/keys/{id}/revoke", keys.revoke, methods=["POST"]),
    # Every screen lives at a real path -- /builder/..., and the console at
    # /platform/... -- not behind a hash: the same single-page app, so the server
    # answers them with index.html. Only these prefixes: /docs, /memstore and other
    # apps on the host must keep reaching their own handlers.
    *([Route(p, _spa, methods=["GET"]) for p in
       ("/builder", "/builder/{path:path}", "/platform", "/platform/{path:path}")]
      if (_UI / "index.html").exists() else []),
    *docs_routes(_DOCS),
    Mount("/", NoCacheStatic(directory=str(_UI), html=True), name="ui")
    if (_UI / "index.html").exists() else Route("/{path:path}", _unbuilt),
]

@contextlib.asynccontextmanager
async def lifespan(app):
    """Sets up the schema, and deliberately starts nothing else.

    There is no background sweeper: a turn is a Temporal workflow, so a dead
    worker is the cluster's problem -- the history survives and another worker
    resumes it. Closing dangling tool calls, which would otherwise need
    sweeping, is the `close_dangling` activity every turn runs before it
    steps.
    """
    db.setup()
    if auth.configured_token() is None:
        # louder than a comment: an unauthenticated /v1 is the difference between
        # a dev server and an open tap on the provider account
        print(f"[auth] {auth.ENV_VAR} is unset -- /v1 is OPEN. Fine locally, "
              f"never behind a public URL.", flush=True)
    yield


app = Starlette(routes=routes, lifespan=lifespan,
                middleware=[Middleware(auth.BearerToken)])
