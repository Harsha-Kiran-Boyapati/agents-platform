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


def _bad_sandbox(cfg) -> str | None:
    """ADR-0015. Absent or `{}` is the `turn` lifecycle every agent had before.

    `start` is the command that serves what the agent built; the platform runs
    it in the background whenever it starts a box for the session, so a fresh
    box serves the last turn's files without the agent doing anything.

    `template` is the image a session's first box starts from (an E2B template
    name; the local backend ignores it). Later boxes start from the session's
    snapshot, which already holds whatever the template put there.
    """
    if cfg is None or cfg == {}:
        return None
    if not isinstance(cfg, dict):
        return "sandbox must be an object"
    unknown = set(cfg) - {"lifecycle", "port", "start", "idle_seconds", "template", "save"}
    if unknown:
        return f"sandbox: unknown field(s) {sorted(unknown)}"
    if cfg.get("lifecycle", "turn") not in ("turn", "session"):
        return 'sandbox.lifecycle must be "turn" or "session"'
    if "port" in cfg and (not isinstance(cfg["port"], int) or isinstance(cfg["port"], bool)
                          or not 1 <= cfg["port"] <= 65535):
        return "sandbox.port must be an integer port"
    if "start" in cfg and not isinstance(cfg["start"], str):
        return "sandbox.start must be a command string"
    if "template" in cfg and (not isinstance(cfg["template"], str) or not cfg["template"].strip()):
        return "sandbox.template must be a template name"
    if "save" in cfg:
        sv = cfg["save"]
        if (not isinstance(sv, dict) or set(sv) - {"dir", "exclude", "after"}
                or not isinstance(sv.get("dir"), str) or not sv["dir"].strip()
                or sv["dir"].startswith("/") or ".." in sv["dir"].split("/")
                or not isinstance(sv.get("exclude", []), list)
                or any(not isinstance(e, str) or not e or "/" in e for e in sv.get("exclude", []))
                or not isinstance(sv.get("after", ""), str)):
            return ('sandbox.save is {"dir": a relative folder, "exclude": [names], '
                    '"after": a command}')
        if cfg.get("lifecycle") != "session":
            return 'sandbox.save needs lifecycle "session"'
    if "idle_seconds" in cfg and (not isinstance(cfg["idle_seconds"], int)
                                  or isinstance(cfg["idle_seconds"], bool)
                                  or cfg["idle_seconds"] < 60):
        return "sandbox.idle_seconds must be an integer of at least 60"
    if cfg.get("lifecycle") != "session" and ("port" in cfg or "start" in cfg):
        return 'sandbox.port and sandbox.start need lifecycle "session": a box that ' \
               'dies every turn has nothing to serve'
    return None


def _bad_visibility(v) -> str | None:
    if v is not None and v not in ("public", "private"):
        return 'visibility must be "public" or "private"'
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
    bad = _bad_permissions(b.get("permissions")) or _bad_sandbox(b.get("sandbox")) \
        or _bad_visibility(b.get("visibility"))
    if bad:
        return J({"error": bad}, status_code=400)
    a = agents.create(visibility=b.get("visibility") or "public", name=b["name"], model=b.get("model"), system=b.get("system"),
                      description=b.get("description"), tools=b.get("tools"), metadata=md,
                      permissions=b.get("permissions"), sandbox=b.get("sandbox"),
                      owner=auth.principal(request).id)
    return J(a, status_code=201)


def list_(request: Request):
    who = auth.principal(request)
    try:
        p = _page.params(request)
        out = _page.run(agents.list_all, **p,
                        include_archived=request.query_params.get("include_archived") == "true",
                        visible_to=None if who.admin else who.id)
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
    bad = _bad_permissions(b.get("permissions")) or _bad_sandbox(b.get("sandbox")) \
        or _bad_visibility(b.get("visibility"))
    if bad:
        return J({"error": bad}, status_code=400)
    if "visibility" in b and agents.get(request.path_params["id"]):
        agents.set_visibility(request.path_params["id"], b["visibility"])
    fields = {k: b[k] for k in ("model", "system", "description", "tools", "metadata",
                                "permissions", "sandbox") if k in b}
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
