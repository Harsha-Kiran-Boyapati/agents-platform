"""Shared list-endpoint plumbing: reads the paging query params, and turns a
bad cursor into a 400 instead of a 500.

Every list route needs the same four params and the same failure mode, so they
live here rather than being retyped -- and forgotten -- four times.
"""
from __future__ import annotations

from starlette.requests import Request

from store.cursor import BadCursor

MAX_LIMIT = 200


class Invalid(Exception):
    """A 400 the caller can read. Carries the message, not a status code."""


def params(request: Request, *, default_limit: int = 50,
           default_order: str = "desc") -> dict:
    qp = request.query_params
    order = qp.get("order", default_order)
    if order not in ("asc", "desc"):
        raise Invalid('order must be "asc" or "desc"')
    raw = qp.get("limit")
    if raw is None:
        limit = default_limit
    else:
        try:
            limit = int(raw)
        except ValueError:
            raise Invalid("limit must be an integer") from None
        # clamped, not rejected: a caller asking for everything gets a page, and
        # an unbounded limit is how one request reads a million events
        if limit < 1:
            raise Invalid("limit must be at least 1")
        limit = min(limit, MAX_LIMIT)
    return {"limit": limit, "order": order, "after": qp.get("after")}


def run(fn, **kw) -> dict:
    """Call a store paging function, translating cursor errors."""
    try:
        return fn(**kw)
    except BadCursor as e:
        raise Invalid(str(e)) from None
