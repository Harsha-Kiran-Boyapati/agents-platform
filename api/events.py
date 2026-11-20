import asyncio
from datetime import datetime

from sse_starlette.sse import EventSourceResponse
from starlette.requests import Request

from harness import worker
from projections.transcript import preview, to_transcript
from store import events as log
from store import sessions

from . import _page, auth, limits
from ._json import J, event_json

def queue_one(session_id: str, e: dict, request_key: str | None = None) -> dict:
    payload = {k: v for k, v in e.items() if k != "type"}
    return log.queue(session_id, e["type"], request_key=request_key, **payload)


KIND = {"user.interrupt": "interrupt", "user.tool_confirmation": "confirmation"}


async def spawn_turn(session_id: str, kinds: list[str] | None = None) -> bool:
    """Ring the doorbell, after the events are already durable.

    Signal-with-start, so there is no window between "is a turn running?" and
    "start one" -- the race that used to leave a message arriving mid-turn
    queued until some later POST happened to notice it.
    """
    tid = sessions.primary_thread(session_id)["id"]
    kind = next((KIND[t] for t in (kinds or []) if t in KIND), "message")
    if not await worker.dispatch(session_id, tid, kind):
        return False
    # The session is running the moment we have accepted work for it, and the
    # response has to say so, because the reference returns `running`. Marking
    # it here rather than in the workflow is what makes that synchronous. The
    # SESSION bracket is an aggregate, so setting it here is correct; the THREAD
    # bracket stays the workflow's, which is why open_turn still calls
    # begin_session for the paths that do not come through here.
    if sessions.begin_session(session_id):
        log.append(session_id, "session.status_running")
    return True


def _bad_event(e: dict) -> str | None:
    """Validate a confirmation at the edge.

    `deny_message` only with `deny`, as the reference requires -- an approval
    carrying a refusal message is a caller bug, and accepting it would put a
    contradiction in an append-only log where it cannot be corrected.
    """
    if e.get("type") != "user.tool_confirmation":
        return None
    if not e.get("tool_use_id"):
        return "user.tool_confirmation needs a tool_use_id"
    if e.get("result") not in ("approve", "deny"):
        return 'user.tool_confirmation result must be "approve" or "deny"'
    if e.get("deny_message") and e["result"] != "deny":
        return "deny_message is only allowed when result is deny"
    return None


async def send(request: Request):
    sid = request.path_params["id"]
    s = sessions.get(sid)
    if s is None:
        return J({"error": "not found"}, status_code=404)
    if s["archived_at"]:
        return J({"error": "cannot send events to archived session"}, status_code=400)
    b = await request.json()
    events_in = b.get("events", [])
    for e in events_in:
        bad = _bad_event(e)
        if bad:
            return J({"error": bad}, status_code=400)
    who = auth.principal(request)
    if (not who.admin and s["status"] != "running"
            and any(e.get("type") != "user.interrupt" for e in events_in)):
        # an interrupt is how someone stops a turn, so it is never refused; a
        # session already running adds no concurrency by being sent another message
        refusal = limits.too_many_running(who.id, excluding=sid)
        if refusal:
            return J({"error": refusal}, status_code=429)
    # One key covers the whole request, suffixed per event, because the unit a
    # client retries is the POST and not an event inside it. Without the suffix a
    # two-event send would collide with itself on the second row.
    key = (request.headers.get("idempotency-key") or "").strip() or None
    if key and len(key) > 255:
        return J({"error": "idempotency-key must be at most 255 characters"},
                 status_code=400)
    out = [queue_one(sid, e, f"{key}:{n}" if key else None)
           for n, e in enumerate(events_in)]
    await spawn_turn(sid, [e["type"] for e in out])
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
