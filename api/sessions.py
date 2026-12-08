from starlette.requests import Request

from store import agents, sessions

from . import _page, auth, limits
from ._json import J, session_json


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
    bad = _bad_budget(b.get("budget"))
    if bad:
        return J({"error": bad}, status_code=400)
    who = auth.principal(request)
    if not who.admin:
        # someone else's agent is not found, as it is everywhere else
        if agents.owner_of(aid) != who.id and not agents.is_product(aid):
            return J({"error": "not found"}, status_code=404)
        refusal = limits.too_many_created(who.id) or (
            limits.too_many_running(who.id) if b.get("initial_events") else None)
        if refusal:
            return J({"error": refusal}, status_code=429)
    s = sessions.create(agent_id=aid, version=version, overrides=overrides,
                        title=b.get("title"), budget=b.get("budget"), owner=who.id)
    from . import events as ev
    for e in b.get("initial_events") or []:
        ev.queue_one(s["id"], e)
    if b.get("initial_events"):
        await ev.spawn_turn(s["id"])
        s = sessions.get(s["id"])
    return J(session_json(s), status_code=201)


def list_(request: Request):
    qp = request.query_params
    try:
        who = auth.principal(request)
        out = _page.run(sessions.list_all, agent_id=qp.get("agent_id"),
                        status=qp.get("status"), visible_to=None if who.admin else who.id,
                        include_archived=qp.get("include_archived") != "false",
                        **_page.params(request))
    except _page.Invalid as e:
        return J({"error": str(e)}, status_code=400)
    out["data"] = [session_json(r) for r in out["data"]]
    return J(out)


def get(request: Request):
    s = sessions.get(request.path_params["id"])
    return J(session_json(s)) if s else J({"error": "not found"}, status_code=404)


async def update(request: Request):
    sid = request.path_params["id"]
    b = await request.json()
    if sessions.get(sid) is None:
        return J({"error": "not found"}, status_code=404)
    from store import events as log
    if "title" in b:
        sessions.set_title(sid, b["title"])
        log.append(sid, "session.updated", title=b["title"])
    if "budget" in b:
        bad = _bad_budget(b["budget"])
        if bad:
            return J({"error": bad}, status_code=400)
        if sessions.set_budget(sid, b["budget"]) is None:
            return J({"error": "cannot change the budget of a running session; "
                               "interrupt it first"}, status_code=409)
        log.append(sid, "session.updated", budget=b["budget"])
    return J(session_json(sessions.get(sid)))


def _bad_budget(budget) -> str | None:
    """The reference's shape, validated at the edge.

    An amount is integer minor units as a *string* -- the same shape
    `cost.as_money` emits, so a budget set from a reported cost round-trips.
    Accepting a float here would put money in binary floating point, which
    ADR-0004 exists to avoid.
    """
    if budget is None:
        return None
    if not isinstance(budget, dict):
        return "budget must be an object"
    m = budget.get("max_list_cost")
    if not isinstance(m, dict) or "amount" not in m:
        return 'budget needs max_list_cost with an amount, e.g. ' \
               '{"type":"limit","max_list_cost":{"amount":"2500","currency":"USD"}}'
    amount = m["amount"]
    if isinstance(amount, bool) or not isinstance(amount, (str, int)):
        return "max_list_cost.amount must be an integer number of minor units, as a string"
    try:
        if int(amount) < 0:
            return "max_list_cost.amount cannot be negative"
    except (TypeError, ValueError):
        return "max_list_cost.amount must be an integer number of minor units, as a string"
    if m.get("currency", "USD") != "USD":
        return "only USD is supported"
    return None


async def archive(request: Request):
    """Idle only. A running session is interrupted first -- the reference
    refuses a force flag, so we do not offer one either."""
    sid = request.path_params["id"]
    s = sessions.get(sid)
    if s is None:
        return J({"error": "not found"}, status_code=404)
    if s["archived_at"]:
        return J(session_json(s))
    out = sessions.archive(sid)
    if out is None:
        return J({"error": "cannot archive a running session; interrupt it first"},
                 status_code=409)
    from store import events as log
    log.append(sid, "session.updated", archived=True)
    return J(session_json(out))


async def delete(request: Request):
    sid = request.path_params["id"]
    if sessions.get(sid) is None:
        return J({"error": "not found"}, status_code=404)
    if not sessions.delete(sid):
        return J({"error": "cannot delete a running session; interrupt it first"},
                 status_code=409)
    return J({"id": sid, "deleted": True})


def preview(request: Request):
    """Where a `session`-lifecycle agent's app answers (ADR-0015).

    A URL, never the sandbox id on its own -- though the E2B form embeds it, so
    a consumer that parses the host could learn it. Hiding it is what a proxy of
    ours would do; until then the URL is the preview.
    """
    s = sessions.get(request.path_params["id"])
    if s is None:
        return J({"error": "not found"}, status_code=404)
    cfg = (s.get("agent_snapshot") or {}).get("sandbox") or {}
    if cfg.get("lifecycle") != "session" or not cfg.get("port"):
        return J({"error": "this session's agent serves nothing"}, status_code=404)
    if not s.get("sandbox_instance"):
        return J({"url": None, "port": cfg["port"],
                  "reason": "nothing built yet: the box starts with the first tool call"})
    import sandbox   # the box's address is the backend's to compute
    b = sandbox.backend()
    # a box that was killed or expired still has an address, and it answers 502;
    # reconnecting wakes a paused one and tells us about a gone one
    if not b.resume(s["sandbox_instance"]):
        return J({"url": None, "port": cfg["port"], "stopped": True,
                  "reason": "the sandbox has stopped; send a message and it restarts "
                            "from your last saved version"})
    return J({"url": b.expose(s["sandbox_instance"], cfg["port"]),
              "port": cfg["port"]})


def threads(request: Request):
    return J({"data": sessions.threads(request.path_params["id"])})
