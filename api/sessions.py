from starlette.requests import Request

from store import sessions

from ._json import J


async def create(request: Request):
    b = await request.json()
    agent = b.get("agent")
    if not agent:
        return J({"error": "agent is required"}, status_code=400)
    aid, version, overrides = agent, None, None
    if isinstance(agent, dict):
        aid, version = agent.get("id"), agent.get("version")
        if agent.get("type") == "agent_with_overrides":
            overrides = {k: agent[k] for k in ("model", "system", "tools") if k in agent}
    for e in b.get("initial_events") or []:
        if e.get("type") != "user.message":
            return J({"error": f'initial_events: "{e.get("type")}" is not accepted'},
                     status_code=400)
    s = sessions.create(agent_id=aid, version=version, overrides=overrides,
                        title=b.get("title"))
    from . import events as ev
    for e in b.get("initial_events") or []:
        ev.queue_one(s["id"], e)
    if b.get("initial_events"):
        ev.spawn_turn(s["id"])
        s = sessions.get(s["id"])
    return J(s, status_code=201)


def list_(request: Request):
    qp = request.query_params
    return J({"data": sessions.list_all(qp.get("agent_id"), qp.get("status"))})


def get(request: Request):
    s = sessions.get(request.path_params["id"])
    return J(s) if s else J({"error": "not found"}, status_code=404)


async def update(request: Request):
    sid = request.path_params["id"]
    b = await request.json()
    if sessions.get(sid) is None:
        return J({"error": "not found"}, status_code=404)
    if "title" in b:
        sessions.set_title(sid, b["title"])
        from store import events as log
        log.append(sid, "session.updated", title=b["title"])
    return J(sessions.get(sid))


def threads(request: Request):
    return J({"data": sessions.threads(request.path_params["id"])})
