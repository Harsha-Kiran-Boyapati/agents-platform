import asyncio
from concurrent.futures import ThreadPoolExecutor

from sse_starlette.sse import EventSourceResponse
from starlette.requests import Request

from projections.transcript import preview, to_transcript
from runtime import worker
from store import events as log
from store import sessions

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
    types = qp.getlist("types") or None
    evs = log.read(sid, types=types, order=qp.get("order", "asc"),
                   limit=int(qp["limit"]) if "limit" in qp else None)
    if qp.get("preview"):        # the inspector's Preview column
        return J({"data": [{"id": e["id"], "type": e["type"],
                            "processed_at": event_json(e)["processed_at"],
                            "preview": preview(e)} for e in evs]})
    return J({"data": [event_json(e) for e in evs]})


def transcript(request: Request):
    return J({"data": to_transcript(log.read(request.path_params["id"]))})


async def stream(request: Request):
    sid = request.path_params["id"]

    async def gen():
        # tail from a cursor. Re-reading the whole log each poll and filtering
        # client-side made the stream's cost grow with the session's length.
        cursor = None
        idle_rounds = 0
        while not await request.is_disconnected():
            fresh = await asyncio.to_thread(
                lambda: [e for e in log.read(sid, after=cursor) if e["processed_at"]])
            for e in fresh:
                cursor = e["processed_at"]
                yield {"event": e["type"], "data": J(event_json(e)).render(event_json(e)).decode()}
            s = await asyncio.to_thread(sessions.get, sid)
            idle_rounds = idle_rounds + 1 if (s and s["status"] != "running" and not fresh) else 0
            if idle_rounds > 3:
                return
            await asyncio.sleep(0.4)

    return EventSourceResponse(gen())
