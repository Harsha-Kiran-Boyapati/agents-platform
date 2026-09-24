"""Agents: stable id, version counter, immutable version rows."""
from __future__ import annotations

import json

from . import db, ids

DEFAULT_MODEL = "meta/muse-spark-1.3-contributor"


def _norm_model(model) -> dict:
    """A model string normalises to an object, as the reference does."""
    if isinstance(model, str):
        return {"id": model}
    return dict(model)


def create(*, name: str, model=None, system: str | None = None,
           description: str | None = None, tools: list | None = None,
           metadata: dict | None = None) -> dict:
    aid = ids.agent()
    db.one("""INSERT INTO agents (id, name, current_version) VALUES (%s, %s, 1) RETURNING id""",
           aid, name)
    db.one("""INSERT INTO agent_versions (agent_id, version, model, system, description,
                                          tools, metadata)
              VALUES (%s, 1, %s, %s, %s, %s, %s) RETURNING agent_id""",
           aid, json.dumps(_norm_model(model or DEFAULT_MODEL)), system, description,
           json.dumps(tools or []), json.dumps(metadata or {}))
    return get(aid)


def get(agent_id: str, version: int | None = None) -> dict | None:
    a = db.one("SELECT * FROM agents WHERE id = %s", agent_id)
    if not a:
        return None
    v = db.one("SELECT * FROM agent_versions WHERE agent_id = %s AND version = %s",
               agent_id, version or a["current_version"])
    return {**a, **{k: v[k] for k in ("version", "model", "system", "description",
                                      "tools", "metadata")}}


def resolve(agent_id: str, version: int | None = None, overrides: dict | None = None) -> dict:
    """The snapshot a session runs: the version, with overrides replacing fields."""
    base = get(agent_id, version)
    snap = {k: base[k] for k in ("name", "version", "model", "system", "tools")}
    snap["id"] = base["id"]
    for k, val in (overrides or {}).items():
        if k in ("model", "system", "tools"):
            snap[k] = _norm_model(val) if k == "model" and val else val
    return snap


def list_all(limit: int = 50) -> list[dict]:
    rows = db.q("""SELECT id FROM agents WHERE archived_at IS NULL
                   ORDER BY created_at DESC LIMIT %s""", limit)
    return [get(r["id"]) for r in rows]


def purge(agent_id: str) -> None:
    """Delete an agent and everything downstream of it.

    `sessions.agent_id` has no ON DELETE CASCADE on purpose -- an agent with
    live sessions should not vanish under them -- so the sessions go first and
    take their threads and events with them.

    This is a housekeeping verb, not a product one: nothing in the API routes
    to it. Tests use it so a run does not leave a thousand rows behind.
    """
    db.q("DELETE FROM sessions WHERE agent_id = %s", agent_id)
    db.q("DELETE FROM agents WHERE id = %s", agent_id)
