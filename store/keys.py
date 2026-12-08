"""Invite keys (ADR-0013).

A key is one person. What they create is theirs, and what they spend counts against
a cap. They are reached by a secret shown once, by Google sign-in once the admin has
invited their email (ADR-0014), or both. Only SHA-256s are stored -- fast on
purpose: a secret is 256 bits of randomness, so there is nothing for a slow hash to
defend against, and the lookup happens on every request.
"""
from __future__ import annotations

import hashlib
import os
import secrets
from decimal import ROUND_CEILING, Decimal

from . import db, ids

PREFIX = "plat_"
LOGIN_PREFIX = "sess_"
LOGIN_DAYS = 30
ADMIN = "admin"
_COLS = "id, label, email, spend_cap_cents, created_at, revoked_at"


def default_cap_cents() -> int:
    """The cap a new key gets when the admin does not say. `PLATFORM_DEFAULT_CAP_CENTS`,
    $1 if unset. A function, so a test or a restart-free change of environment is seen."""
    return int(os.environ.get("PLATFORM_DEFAULT_CAP_CENTS", "100"))


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def create(label: str, cap_cents: int | None = None, *,
           email: str | None = None) -> tuple[dict, str | None]:
    """Returns the row and the secret. The secret is not recoverable afterwards.

    A key made for an email has no secret: Google is how that person gets in, and a
    credential nobody asked for is one more thing to leak.
    """
    secret = None if email else PREFIX + secrets.token_urlsafe(32)
    cap = default_cap_cents() if cap_cents is None else cap_cents
    row = db.one(f"""INSERT INTO api_keys (id, label, email, key_hash, spend_cap_cents)
                     VALUES (%s, %s, %s, %s, %s) RETURNING {_COLS}""",
                 ids.key(), label, email, _hash(secret) if secret else None, cap)
    return row, secret


def resolve(secret: str) -> dict | None:
    """The live person behind a presented secret, or None.

    A key's own secret, or the login a Google sign-in handed out -- for a guest, or
    for an admin address (`"admin": True`). Either way a revoked key, or an address
    taken off the admin list, does not resolve, which is what ends every login at once.
    """
    if secret.startswith(LOGIN_PREFIX):
        row = db.one("""SELECT l.key_id, l.admin_email, k.label, k.spend_cap_cents,
                               k.revoked_at
                        FROM logins l LEFT JOIN api_keys k ON k.id = l.key_id
                        WHERE l.token_hash = %s AND l.expires_at > now()""", _hash(secret))
        if row is None:
            return None
        if row["admin_email"] is not None:
            # still on the list? Checked now, not when they signed in
            return ({"id": ADMIN, "admin": True, "label": row["admin_email"]}
                    if row["admin_email"] in admin_emails() else None)
        if row["revoked_at"] is not None:
            return None
        return {"id": row["key_id"], "label": row["label"],
                "spend_cap_cents": row["spend_cap_cents"]}
    if not secret.startswith(PREFIX):
        return None
    return db.one("""SELECT id, label, spend_cap_cents FROM api_keys
                     WHERE key_hash = %s AND revoked_at IS NULL""", _hash(secret))


def by_email(email: str) -> dict | None:
    """The live invite for a verified email, or None. The allowlist."""
    return db.one("""SELECT id, label, email, spend_cap_cents FROM api_keys
                     WHERE lower(email) = %s AND revoked_at IS NULL""", email.lower())


def open_signin() -> bool:
    """`PLATFORM_OPEN_SIGNIN=1`: any verified Google address may sign in and gets the
    default cap, instead of needing an invite. Off unless set, so a bare server stays
    closed; the deployed compose file turns it on."""
    return os.environ.get("PLATFORM_OPEN_SIGNIN", "").strip().lower() in ("1", "true", "yes")


def ever_invited(email: str) -> bool:
    """Has this address had a key at all, revoked or not? Open sign-in must not hand
    a fresh key to someone the admin revoked."""
    return db.one("SELECT 1 AS x FROM api_keys WHERE lower(email) = %s", email.lower()) is not None


def admin_emails() -> set[str]:
    """`PLATFORM_ADMIN_EMAILS`: comma-separated addresses that sign in as the admin.
    Lowercased and trimmed, blanks dropped -- so an empty setting is an empty set, and
    nothing, a blank address included, can match it. Read each time, so a change takes
    effect on restart without anyone being logged out by hand."""
    raw = os.environ.get("PLATFORM_ADMIN_EMAILS", "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def login(key_id: str | None = None, *, admin_email: str | None = None) -> str:
    """Sign someone in: a new credential for their browser. Returned once. For a
    person (`key_id`) or for an admin address -- the admin is not a key."""
    assert (key_id is None) != (admin_email is None), "a login is for one or the other"
    db.q("DELETE FROM logins WHERE expires_at < now()")       # sweep as we go
    secret = LOGIN_PREFIX + secrets.token_urlsafe(32)
    db.q("""INSERT INTO logins (token_hash, key_id, admin_email, expires_at)
            VALUES (%s, %s, %s, now() + make_interval(days => %s))""",
         _hash(secret), key_id, admin_email, LOGIN_DAYS)
    return secret


def logout(secret: str) -> None:
    db.q("DELETE FROM logins WHERE token_hash = %s", _hash(secret))


def revoke(key_id: str) -> dict | None:
    return db.one(f"""UPDATE api_keys SET revoked_at = COALESCE(revoked_at, now())
                     WHERE id = %s
                     RETURNING {_COLS}""", key_id)


def update(key_id: str, *, label: str | None = None, cap_cents: int | None = None) -> dict | None:
    return db.one(f"""UPDATE api_keys
                     SET label = COALESCE(%s, label),
                         spend_cap_cents = COALESCE(%s, spend_cap_cents)
                     WHERE id = %s
                     RETURNING {_COLS}""",
                  label, cap_cents, key_id)


def spent_usd(owner: str) -> Decimal:
    """What the provider charged for this person, exactly.

    Model spend only -- the real money out of the OpenRouter account. Summed from
    the cost each request reported, plus what their deleted sessions had spent, so
    deleting a session does not reset the meter.
    """
    live = db.one("""SELECT COALESCE(SUM((e.payload->'model_usage'->>'cost')::numeric), 0) AS n
                     FROM events e JOIN sessions s ON s.id = e.session_id
                     WHERE s.owner = %s AND e.type = 'span.model_request_end'""", owner)["n"]
    gone = db.one("SELECT spent_deleted_usd AS n FROM api_keys WHERE id = %s", owner)
    return Decimal(live) + Decimal((gone or {}).get("n") or 0)


def over_cap(owner: str) -> Decimal | None:
    """The cap in dollars if this person has spent it, else None. The admin and
    anything that is not a key have no cap."""
    row = db.one("SELECT spend_cap_cents FROM api_keys WHERE id = %s", owner)
    if row is None:
        return None
    cap = Decimal(row["spend_cap_cents"]) / 100
    return cap if spent_usd(owner) >= cap else None


def total_cap_cents() -> int | None:
    """`PLATFORM_TOTAL_CAP_CENTS`: the most all guests together may cost, or None for
    no ceiling. Each person's cap bounds one person; this bounds the number of
    people, which an open sign-in makes unbounded."""
    v = os.environ.get("PLATFORM_TOTAL_CAP_CENTS", "").strip()
    return int(v) if v else None


def guests_spent_usd() -> Decimal:
    """What everyone but the admin has cost, exactly: live sessions plus what deleted
    ones had spent."""
    live = db.one("""SELECT COALESCE(SUM((e.payload->'model_usage'->>'cost')::numeric), 0) AS n
                     FROM events e JOIN sessions s ON s.id = e.session_id
                     WHERE s.owner <> %s AND e.type = 'span.model_request_end'""", ADMIN)["n"]
    gone = db.one("SELECT COALESCE(SUM(spent_deleted_usd), 0) AS n FROM api_keys")["n"]
    return Decimal(live) + Decimal(gone)


def over_total_cap(owner: str) -> Decimal | None:
    """The ceiling in dollars if the guests have spent it, else None. Never the admin."""
    cap = total_cap_cents()
    if cap is None or owner == ADMIN:
        return None
    limit = Decimal(cap) / 100
    return limit if guests_spent_usd() >= limit else None


def fold_deleted(owner: str, session_id: str) -> None:
    """Add a session's spend to its owner's running total. Called before the
    session is deleted, because deleting it deletes the events the sum reads."""
    db.q("""UPDATE api_keys SET spent_deleted_usd = spent_deleted_usd + (
                SELECT COALESCE(SUM((e.payload->'model_usage'->>'cost')::numeric), 0)
                FROM events e WHERE e.session_id = %s AND e.type = 'span.model_request_end')
            WHERE id = %s""", session_id, owner)


def list_all() -> list[dict]:
    rows = db.q(f"""SELECT {_COLS} FROM api_keys ORDER BY created_at DESC""")
    for r in rows:
        # rounded up, as everywhere else. Not -(-x // 1): Decimal floor division
        # truncates toward zero, which rounds a $0.00006 spend down to nothing
        r["spent_cents"] = int((spent_usd(r["id"]) * 100).to_integral_value(rounding=ROUND_CEILING))
    return rows
