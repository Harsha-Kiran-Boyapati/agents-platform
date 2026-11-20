"""Invite keys, admin only (ADR-0013). The middleware answers 404 to anyone else,
so there is nothing here to check."""
from starlette.requests import Request

from store import keys

from ._json import J


def _bad(body: dict, *, creating: bool) -> str | None:
    label, cap = body.get("label"), body.get("spend_cap_cents")
    if creating and not (isinstance(label, str) and label.strip()):
        return "label is required: who is this key for?"
    if label is not None and (not isinstance(label, str) or len(label) > 80):
        return "label must be a string of at most 80 characters"
    if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int) or cap < 0):
        return "spend_cap_cents must be a non-negative integer number of cents"
    return None


async def create(request: Request):
    b = await request.json()
    bad = _bad(b, creating=True)
    if bad:
        return J({"error": bad}, status_code=400)
    row, secret = keys.create(b["label"].strip(), b.get("spend_cap_cents"))
    # the only time the secret is ever shown
    return J({**row, "key": secret}, status_code=201)


def list_(request: Request):
    return J({"data": keys.list_all()})


async def update(request: Request):
    b = await request.json()
    bad = _bad(b, creating=False)
    if bad:
        return J({"error": bad}, status_code=400)
    row = keys.update(request.path_params["id"], label=b.get("label"),
                      cap_cents=b.get("spend_cap_cents"))
    return J(row) if row else J({"error": "not found"}, status_code=404)


def revoke(request: Request):
    row = keys.revoke(request.path_params["id"])
    return J(row) if row else J({"error": "not found"}, status_code=404)
