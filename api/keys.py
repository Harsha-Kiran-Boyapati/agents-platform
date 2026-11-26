"""Invite keys, admin only (ADR-0013). The middleware answers 404 to anyone else,
so there is nothing here to check."""
from psycopg.errors import UniqueViolation
from starlette.requests import Request

from store import keys

from ._json import J


def _bad(body: dict, *, creating: bool) -> str | None:
    label, cap, email = body.get("label"), body.get("spend_cap_cents"), body.get("email")
    if "email" in body and not (isinstance(email, str) and "@" in email and len(email) <= 254):
        return "email must be an address, such as the one they sign in to Google with"
    if creating and not (isinstance(label, str) and label.strip()) and "email" not in body:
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
    email = b["email"].strip().lower() if "email" in b else None
    label = (b.get("label") or email or "").strip()
    try:
        row, secret = keys.create(label, b.get("spend_cap_cents"), email=email)
    except UniqueViolation:
        return J({"error": f"{email} is already invited"}, status_code=409)
    # an invite by email has no secret: that person signs in with Google. Otherwise
    # this is the only time the secret is ever shown
    return J({**row, **({"key": secret} if secret else {})}, status_code=201)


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
