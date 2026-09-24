import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from sse_starlette.sse import EventSourceResponse
from starlette.requests import Request

from projections.transcript import preview, to_transcript
from harness import worker
from store import events as log
from store import sessions

from . import _page
from ._json import J, event_json

POOL = ThreadPoolExecutor(max_workers=4)


def queue_one(session_id: str, e: dict) -> dict:
    payload = {k: v for k, v in e.items() if k != "type"}
    return log.queue(session_id, e["type"], **payload)


def spawn_turn(session_id: str) -> bool:
    """Claim in this thread so the response already says `running`, then drive
    it in the background."""
    if not worker.start_turn(session_id):
        return False
    POOL.submit(worker.drive, session_id)
    return True


async def send(request: Request):
    sid = request.path_params["id"]
    s = sessions.get(sid)
    if s is None:
        return J({"error": "not found"}, status_code=404)
    if s["archived_at"]:
        return J({"error": "cannot send events to archived session"}, status_code=400)
    b = await request.json()
    out = [queue_one(sid, e) for e in b.get("events", [])]
    spawn_turn(sid)
    return J({"data": [{"id": e["id"], "type": e["type"], "processed_at": None} for e in out]},
             status_code=202)


def list_(request: Request):
    sid = request.path_params["id"]
    qp = request.query_params
    try:
        out = _page.run(log.page, session_id=sid, types=qp.getlist("types") or None,
                        thread_id=qp.get("thread_id"),
                        **_page.params(request, default_limit=100, default_order="asc"))
    except _page.Invalid as e:
        return J({"error": str(e)}, status_code=400)
    if qp.get("preview"):        # the inspector's Preview column
        out["data"] = [{"id": e["id"], "type": e["type"],
                        "processed_at": event_json(e)["processed_at"],
                        "preview": preview(e)} for e in out["data"]]
    else:
        out["data"] = [event_json(e) for e in out["data"]]
    return J(out)


def transcript(request: Request):
    return J({"data": to_transcript(log.read(request.path_params["id"]))})


async def stream(request: Request):
    """Tails the log, then hangs up once the session settles.

    The client is an EventSource, so hanging up means it reconnects a few
    seconds later -- which is intended, and is how a session that starts
    running again gets picked up. What was NOT intended: the reconnect used to
    start from `cursor = None` and replay the entire log, so every idle session
    re-delivered all its events every few seconds and the UI refetched itself
    on each one. `Last-Event-ID` is the cure SSE already ships: we stamp each
    event with its `processed_at`, and the browser hands the last one back.
    """
    sid = request.path_params["id"]
    raw = request.headers.get("last-event-id") or request.query_params.get("after")
    # the cursor arrives as text; the column is timestamptz, and psycopg will
    # not compare the two for us
    try:
        start = datetime.fromisoformat(raw.replace("Z", "+00:00")) if raw else None
    except ValueError:
        start = None

    async def gen():
        cursor = start
        idle_rounds = 0
        while not await request.is_disconnected():
            fresh = await asyncio.to_thread(
                lambda: [e for e in log.read(sid, after=cursor) if e["processed_at"]])
            for e in fresh:
                cursor = e["processed_at"]
                body = event_json(e)
                # `id:` is what comes back as Last-Event-ID on the next connect
                yield {"id": body["processed_at"], "event": e["type"],
                       "data": J(body).render(body).decode()}
            s = await asyncio.to_thread(sessions.get, sid)
            idle_rounds = idle_rounds + 1 if (s and s["status"] != "running" and not fresh) else 0
            if idle_rounds > 3:
                return
            await asyncio.sleep(0.4)

    return EventSourceResponse(gen())
