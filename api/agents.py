from starlette.requests import Request

from store import agents

from ._json import J


async def create(request: Request):
    b = await request.json()
    if not b.get("name"):
        return J({"error": "name is required"}, status_code=400)
    md = b.get("metadata") or {}
    if any(not isinstance(v, str) for v in md.values()):
        return J({"error": "metadata values must be strings"}, status_code=400)
    a = agents.create(name=b["name"], model=b.get("model"), system=b.get("system"),
                      description=b.get("description"), tools=b.get("tools"), metadata=md)
    return J(a, status_code=201)


def list_(request: Request):
    return J({"data": agents.list_all()})


def get(request: Request):
    a = agents.get(request.path_params["id"])
    return J(a) if a else J({"error": "not found"}, status_code=404)
