"""A session's saved versions: list, download, restore. Reads are public like all
reads; restoring changes the files, so the middleware leaves it to the owner."""
from starlette.requests import Request
from starlette.responses import Response

import sandbox
from harness import checkpoints as engine
from store import checkpoints, events as log, sessions

from ._json import J


def _session(request: Request):
    return sessions.get(request.path_params["id"])


def list_(request: Request):
    if _session(request) is None:
        return J({"error": "not found"}, status_code=404)
    return J({"data": checkpoints.list_for(request.path_params["id"])})


def _one(request: Request):
    try:
        seq = int(request.path_params["seq"])
    except ValueError:
        return None
    return checkpoints.get(request.path_params["id"], seq)


def download(request: Request):
    c = _one(request)
    if c is None:
        return J({"error": "not found"}, status_code=404)
    name = f"{request.path_params['id']}-v{c['seq']}.tar.gz"
    return Response(bytes(c["data"]), media_type="application/gzip",
                    headers={"content-disposition": f'attachment; filename="{name}"'})


def workspace(request: Request):
    """The session's saved files, newest version, as a .tar.gz. What an app that wants
    to show the files asks for: it needs to know nothing about versions."""
    if _session(request) is None:
        return J({"error": "not found"}, status_code=404)
    sid = request.path_params["id"]
    newest = (checkpoints.list_for(sid) or [None])[0]
    c = newest and checkpoints.get(sid, newest["seq"])
    if not c:
        return J({"error": "no saved files yet"}, status_code=404)
    return Response(bytes(c["data"]), media_type="application/gzip",
                    headers={"cache-control": "no-cache", "etag": f'"{c["id"]}"'})


def restore(request: Request):
    """Put the session's files back as they were in this version, in the live box.

    Needs the box: if it has stopped, the next message starts it from the last
    snapshot, and then this can be asked again. Not while a turn is running: the
    agent would be writing to the same files."""
    s, c = _session(request), _one(request)
    if s is None or c is None:
        return J({"error": "not found"}, status_code=404)
    cfg = (s.get("agent_snapshot") or {}).get("sandbox") or {}
    if not (cfg.get("save") or {}).get("dir"):
        return J({"error": "this session's agent keeps no versions"}, status_code=404)
    if s["status"] == "running":
        return J({"error": "a turn is running; stop it first"}, status_code=409)
    b = sandbox.backend()
    instance = s.get("sandbox_instance")
    if not instance or not b.resume(instance):
        return J({"error": "the sandbox has stopped; send a message to wake it, then restore"},
                 status_code=409)
    why = engine.unpack(instance, cfg, bytes(c["data"]))
    if why:
        return J({"error": f"could not restore: {why[:300]}"}, status_code=500)
    # the dev server picks up most changes by itself; restarting makes it certain
    from tools.preview import RestartPreview
    if cfg.get("start"):
        RestartPreview(instance, cfg).run()
    handle = b.keep(instance, cfg.get("idle_seconds"))
    if handle:
        prior = sessions.set_snapshot(s["id"], handle)
        if prior and prior != handle:
            b.discard(prior)
    engine.save(s["id"], instance, cfg, label=f"Restored version {c['seq']}")
    log.append(s["id"], "session.updated", restored_checkpoint=c["seq"])
    return J({"restored": c["seq"]})
