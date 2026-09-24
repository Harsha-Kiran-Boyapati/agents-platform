"""Opaque cursors. The reference's are opaque and encode their request's order,
so reusing one under a different order is a 400 -- we copy both properties.

Keyset, not OFFSET. Rows are ordered by `(created_at, id)` because ids here are
random uuids, not sortable: `created_at` alone ties, and a tie under OFFSET-free
paging silently drops or repeats the tied rows.
"""
from __future__ import annotations

import base64
import json


class BadCursor(ValueError):
    """Raised when a cursor is unreadable, or was issued under a different
    order. The caller turns this into a 400 -- silently re-sorting would hand
    back a page that overlaps the last one."""


def encode(order: str, key) -> str:
    raw = json.dumps({"o": order, "k": [k.isoformat() if hasattr(k, "isoformat") else k
                                        for k in key]})
    return "page_" + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode(token: str, order: str) -> list:
    body = token[5:] if token.startswith("page_") else token
    body += "=" * (-len(body) % 4)
    try:
        d = json.loads(base64.urlsafe_b64decode(body))
        got, key = d["o"], d["k"]
    except Exception as e:
        raise BadCursor(f"unreadable cursor: {token[:24]}") from e
    if got != order:
        raise BadCursor(f"cursor was issued for order={got}, request asked for {order}")
    return key


def where(order: str, token: str | None, col: str = "created_at",
          alias: str = "", tie: str = "id") -> tuple[str, list]:
    """The keyset predicate for the page after `token`.

    Row-wise comparison rather than `col > x OR (col = x AND tie > y)`: Postgres
    compares tuples natively and the index on (col, tie) is used either way, but
    one line cannot get the OR wrong.

    `tie` is whatever makes the sort total on this table -- `id` for agents and
    sessions, `version` for agent_versions, which has no id of its own.
    """
    if not token:
        return "", []
    p = f"{alias}." if alias else ""
    key = decode(token, order)
    op = ">" if order == "asc" else "<"
    # ::timestamptz because the cursor carries the key as text and psycopg will
    # not compare text to a timestamp column for us -- it raises instead
    return f"AND ({p}{col}, {p}{tie}) {op} (%s::timestamptz, %s)", list(key)


def order_by(order: str, col: str = "created_at", alias: str = "", tie: str = "id") -> str:
    p = f"{alias}." if alias else ""
    d = "ASC" if order == "asc" else "DESC"
    return f"ORDER BY {p}{col} {d}, {p}{tie} {d}"


def page(rows: list[dict], *, order: str, limit: int, col: str = "created_at",
         tie: str = "id") -> dict:
    """Trim an over-fetched list into the reference's envelope.

    Callers ask for limit+1 rows; one extra row is how you know there is a next
    page without a second COUNT query.

    `prev_page` is always null: backward paging needs the query run in the
    inverted order, and nothing consumes it yet. Named here so it reads as a
    decision, not an oversight.
    """
    has_more = len(rows) > limit
    rows = rows[:limit]
    nxt = encode(order, [rows[-1][col], rows[-1][tie]]) if has_more and rows else None
    return {"data": rows, "next_page": nxt, "prev_page": None, "has_more": has_more}
