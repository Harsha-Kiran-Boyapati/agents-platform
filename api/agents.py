from starlette.requests import Request

from store import agents

from . import _page, auth
from ._json import J


POLICIES = ("auto", "always_ask", "always_deny")


def _bad_permissions(permissions) -> str | None:
    """Validated at the edge, and strictly.

    An unrecognised policy falls back to `auto` inside the gate so a bad row
    cannot wedge a session -- but accepting one here would let a caller *think*
    they had gated a tool while it ran freely, which is the worst possible
    failure for this feature.
    """
    if permissions is None:
        return None
    if not isinstance(permissions, dict):
        return "permissions must be an object of tool name to policy"
    for tool, policy in permissions.items():
        if policy not in POLICIES:
            return f'permissions[{tool!r}]: unknown policy {policy!r}; ' \
                   f'expected one of {", ".join(POLICIES)}'
    return None


def _bad_metadata(md) -> bool:
    return any(not isinstance(v, str) for v in (md or {}).values())


async def create(request: Request):
    b = await request.json()
    if not b.get("name"):
        return J({"error": "name is required"}, status_code=400)
    md = b.get("metadata") or {}
    if _bad_metadata(md):
        return J({"error": "metadata values must be strings"}, status_code=400)
    bad = _bad_permissions(b.get("permissions"))
    if bad:
        return J({"error": bad}, status_code=400)
    a = agents.create(name=b["name"], model=b.get("model"), system=b.get("system"),
                      description=b.get("description"), tools=b.get("tools"), metadata=md,
                      permissions=b.get("permissions"),
                      owner=auth.principal(request).id)
    return J(a, status_code=201)


def list_(request: Request):
    try:
        p = _page.params(request)
        who = auth.principal(request)
        out = _page.run(agents.list_all, **p,
                        include_archived=request.query_params.get("include_archived") == "true",
                        owner=None if who.admin else who.id)
    except _page.Invalid as e:
        return J({"error": str(e)}, status_code=400)
    return J(out)


def get(request: Request):
    """`?version=` reads a historical version. The agent row is shared; the
    config fields come from that version."""
    v = request.query_params.get("version")
    try:
        version = int(v) if v is not None else None
    except ValueError:
        return J({"error": "version must be an integer"}, status_code=400)
    a = agents.get(request.path_params["id"], version)
    return J(a) if a else J({"error": "not found"}, status_code=404)


async def update(request: Request):
    """Mints a version only when the config changes.

    `version`, if sent, is a precondition: it must be the current one. That is
    the only concurrency control an immutable-version table needs -- there is
    nothing to merge, so the loser is told to re-read.
    """
    b = await request.json()
    if _bad_metadata(b.get("metadata")):
        return J({"error": "metadata values must be strings"}, status_code=400)
    if "version" in b and not isinstance(b["version"], int):
        return J({"error": "version must be an integer"}, status_code=400)
    bad = _bad_permissions(b.get("permissions"))
    if bad:
        return J({"error": bad}, status_code=400)
    fields = {k: b[k] for k in ("model", "system", "description", "tools", "metadata",
                                "permissions") if k in b}
    try:
        a = agents.update(request.path_params["id"], version=b.get("version"),
                          name=b.get("name"), **fields)
    except agents.StaleVersion as e:
        return J({"error": str(e), "current_version": e.actual}, status_code=409)
    return J(a) if a else J({"error": "not found"}, status_code=404)


def versions(request: Request):
    aid = request.path_params["id"]
    if agents.get(aid) is None:
        return J({"error": "not found"}, status_code=404)
    try:
        out = _page.run(agents.versions, agent_id=aid,
                        **_page.params(request, default_limit=20))
    except _page.Invalid as e:
        return J({"error": str(e)}, status_code=400)
    return J(out)


async def archive(request: Request):
    """Idempotent. Running sessions are left alone: they hold a snapshot of the
    config, so there is nothing to pull out from under them."""
    aid = request.path_params["id"]
    a = agents.get(aid)
    if a is None:
        return J({"error": "not found"}, status_code=404)
    out = agents.archive(aid)
    return J(out if out else a)
