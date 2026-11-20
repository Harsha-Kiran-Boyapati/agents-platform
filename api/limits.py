"""Rate limits for people who are not the admin (ADR-0013).

Two, and both are about one person being able to hurt the platform: too many
turns at once, and sessions created in a loop. The spend cap is the money limit;
these bound the load. Module attributes read at call time, so a test or a
restart with a different environment sees the change.
"""
from __future__ import annotations

import os

from store import db

# `PLATFORM_MAX_RUNNING` concurrent running sessions, and
# `PLATFORM_MAX_SESSIONS_PER_HOUR` new ones, per key.
MAX_RUNNING = int(os.environ.get("PLATFORM_MAX_RUNNING", "2"))
MAX_PER_HOUR = int(os.environ.get("PLATFORM_MAX_SESSIONS_PER_HOUR", "20"))


def too_many_running(owner: str, *, excluding: str | None = None) -> str | None:
    n = db.one("""SELECT count(*) AS n FROM sessions
                  WHERE owner = %s AND status = 'running' AND id <> %s""",
               owner, excluding or "")["n"]
    if n >= MAX_RUNNING:
        return (f"you already have {n} running sessions (the limit is {MAX_RUNNING}); "
                "wait for one to finish or interrupt it")
    return None


def too_many_created(owner: str) -> str | None:
    n = db.one("""SELECT count(*) AS n FROM sessions
                  WHERE owner = %s AND created_at > now() - interval '1 hour'""", owner)["n"]
    if n >= MAX_PER_HOUR:
        return f"you have created {n} sessions in the last hour (the limit is {MAX_PER_HOUR})"
    return None
