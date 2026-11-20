"""Invite keys (ADR-0013).

A key is a credential for one person. What they create is theirs, and what they
spend counts against a cap. The secret is shown once and only its SHA-256 is
stored -- fast on purpose: the secret is 256 bits of randomness, so there is
nothing for a slow hash to defend against, and the lookup happens on every
request.
"""
from __future__ import annotations

import hashlib
import os
import secrets
from decimal import ROUND_CEILING, Decimal

from . import db, ids

PREFIX = "plat_"
ADMIN = "admin"


def default_cap_cents() -> int:
    """The cap a new key gets when the admin does not say. `PLATFORM_DEFAULT_CAP_CENTS`,
    $1 if unset. A function, so a test or a restart-free change of environment is seen."""
    return int(os.environ.get("PLATFORM_DEFAULT_CAP_CENTS", "100"))


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def create(label: str, cap_cents: int | None = None) -> tuple[dict, str]:
    """Returns the row and the secret. The secret is not recoverable afterwards."""
    secret = PREFIX + secrets.token_urlsafe(32)
    cap = default_cap_cents() if cap_cents is None else cap_cents
    row = db.one("""INSERT INTO api_keys (id, label, key_hash, spend_cap_cents)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, label, spend_cap_cents, created_at, revoked_at""",
                 ids.key(), label, _hash(secret), cap)
    return row, secret


def resolve(secret: str) -> dict | None:
    """The live key behind a presented secret, or None. Revoked keys do not resolve."""
    if not secret.startswith(PREFIX):
        return None
    return db.one("""SELECT id, label, spend_cap_cents FROM api_keys
                     WHERE key_hash = %s AND revoked_at IS NULL""", _hash(secret))


def revoke(key_id: str) -> dict | None:
    return db.one("""UPDATE api_keys SET revoked_at = COALESCE(revoked_at, now())
                     WHERE id = %s
                     RETURNING id, label, spend_cap_cents, created_at, revoked_at""", key_id)


def update(key_id: str, *, label: str | None = None, cap_cents: int | None = None) -> dict | None:
    return db.one("""UPDATE api_keys
                     SET label = COALESCE(%s, label),
                         spend_cap_cents = COALESCE(%s, spend_cap_cents)
                     WHERE id = %s
                     RETURNING id, label, spend_cap_cents, created_at, revoked_at""",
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


def fold_deleted(owner: str, session_id: str) -> None:
    """Add a session's spend to its owner's running total. Called before the
    session is deleted, because deleting it deletes the events the sum reads."""
    db.q("""UPDATE api_keys SET spent_deleted_usd = spent_deleted_usd + (
                SELECT COALESCE(SUM((e.payload->'model_usage'->>'cost')::numeric), 0)
                FROM events e WHERE e.session_id = %s AND e.type = 'span.model_request_end')
            WHERE id = %s""", session_id, owner)


def list_all() -> list[dict]:
    rows = db.q("""SELECT id, label, spend_cap_cents, created_at, revoked_at
                   FROM api_keys ORDER BY created_at DESC""")
    for r in rows:
        # rounded up, as everywhere else. Not -(-x // 1): Decimal floor division
        # truncates toward zero, which rounds a $0.00006 spend down to nothing
        r["spent_cents"] = int((spent_usd(r["id"]) * 100).to_integral_value(rounding=ROUND_CEILING))
    return rows
