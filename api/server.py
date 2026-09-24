"""Routes. The API is the surface -- an SDK or CLI is something built on it."""
import contextlib
import pathlib
import threading

from starlette.applications import Starlette
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles


class NoCacheStatic(StaticFiles):
    """Dev UI: never cached. A stale app.js looks exactly like a missing
    feature, and we wasted a round of debugging on that."""

    def file_response(self, *a, **kw):
        r = super().file_response(*a, **kw)
        r.headers["cache-control"] = "no-store"
        return r

from runtime import sweeper
from store import db

from . import agents, events, sessions

_ROOT = pathlib.Path(__file__).parent.parent
_UI = _ROOT / "ui" / "dist" if (_ROOT / "ui" / "dist" / "index.html").exists() else _ROOT / "web"

routes = [
    Route("/v1/agents", agents.create, methods=["POST"]),
    Route("/v1/agents", agents.list_, methods=["GET"]),
    Route("/v1/agents/{id}", agents.get, methods=["GET"]),
    Route("/v1/sessions", sessions.create, methods=["POST"]),
    Route("/v1/sessions", sessions.list_, methods=["GET"]),
    Route("/v1/sessions/{id}", sessions.get, methods=["GET"]),
    Route("/v1/sessions/{id}", sessions.update, methods=["POST"]),
    Route("/v1/sessions/{id}/archive", sessions.archive, methods=["POST"]),
    Route("/v1/sessions/{id}", sessions.delete, methods=["DELETE"]),
    Route("/v1/sessions/{id}/threads", sessions.threads, methods=["GET"]),
    Route("/v1/sessions/{id}/events", events.send, methods=["POST"]),
    Route("/v1/sessions/{id}/events", events.list_, methods=["GET"]),
    Route("/v1/sessions/{id}/events/stream", events.stream, methods=["GET"]),
    Route("/v1/sessions/{id}/transcript", events.transcript, methods=["GET"]),
    # the built React app; `web/` is kept as the no-build fallback
    Mount("/", NoCacheStatic(directory=str(_UI), html=True), name="ui"),
]

@contextlib.asynccontextmanager
async def lifespan(app):
    db.setup()
    stop = threading.Event()
    threading.Thread(target=sweeper.run_forever, args=(10.0, stop), daemon=True).start()
    try:
        yield
    finally:
        stop.set()


app = Starlette(routes=routes, lifespan=lifespan)
