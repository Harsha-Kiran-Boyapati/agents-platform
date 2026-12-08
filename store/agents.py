"""Agents: stable id, version counter, immutable version rows."""
from __future__ import annotations

import json

from . import cursor, db, ids

DEFAULT_MODEL = "meta/muse-spark-1.3-contributor"


def _norm_model(model) -> dict:
    """A model string normalises to an object, as the reference does."""
    if isinstance(model, str):
        return {"id": model}
    return dict(model)


def create(*, name: str, model=None, system: str | None = None,
           description: str | None = None, tools: list | None = None,
           metadata: dict | None = None, permissions: dict | None = None,
           sandbox: dict | None = None, owner: str = "admin",
           visibility: str = "public") -> dict:
    aid = ids.agent()
    db.one("""INSERT INTO agents (id, name, current_version, owner, visibility)
              VALUES (%s, %s, 1, %s, %s) RETURNING id""", aid, name, owner, visibility)
    db.one("""INSERT INTO agent_versions (agent_id, version, model, system, description,
                                          tools, metadata, permissions, sandbox)
              VALUES (%s, 1, %s, %s, %s, %s, %s, %s, %s) RETURNING agent_id""",
           aid, json.dumps(_norm_model(model or DEFAULT_MODEL)), system, description,
           json.dumps(tools or []), json.dumps(metadata or {}),
           json.dumps(permissions or {}), json.dumps(sandbox or {}))
    return get(aid)


def get(agent_id: str, version: int | None = None) -> dict | None:
    a = db.one("SELECT * FROM agents WHERE id = %s", agent_id)
    if not a:
        return None
    v = db.one("SELECT * FROM agent_versions WHERE agent_id = %s AND version = %s",
               agent_id, version or a["current_version"])
    return {**a, **{k: v[k] for k in ("version", "model", "system", "description",
                                      "tools", "metadata", "permissions", "sandbox")}}


def resolve(agent_id: str, version: int | None = None, overrides: dict | None = None) -> dict:
    """The snapshot a session runs: the version, with overrides replacing fields."""
    base = get(agent_id, version)
    snap = {k: base[k] for k in ("name", "version", "model", "system", "tools",
                                 "permissions", "sandbox")}
    snap["id"] = base["id"]
    for k, val in (overrides or {}).items():
        if k in ("model", "system", "tools", "permissions"):
            snap[k] = _norm_model(val) if k == "model" and val else val
    return snap


class StaleVersion(Exception):
    """The caller's `version` is not the current one. Someone else updated the
    agent in between -- we refuse rather than silently branching from an old
    config, because the new version would then be missing their change."""

    def __init__(self, expected: int, actual: int):
        super().__init__(f"version {expected} is not current (current is {actual})")
        self.expected, self.actual = expected, actual


# The fields a version row carries. Not the whole row: `created_at` and
# `agent_id` are bookkeeping, and comparing them would make every update a
# change.
FIELDS = ("model", "system", "description", "tools", "metadata", "permissions",
          "sandbox")


def update(agent_id: str, *, version: int | None = None, name: str | None = None,
           **fields) -> dict | None:
    """Mint a new version -- but only if the config actually differs.

    A no-op update returning a fresh version number would make version history
    a log of who called the API rather than of what the agent was, and every
    session pinned to a version would drift for no reason.

    `name` lives on the agent, not the version: renaming is not a config change,
    so it never mints a version.
    """
    a = db.one("SELECT * FROM agents WHERE id = %s", agent_id)
    if not a:
        return None
    if version is not None and version != a["current_version"]:
        raise StaleVersion(version, a["current_version"])

    cur = get(agent_id)
    proposed = {k: cur[k] for k in FIELDS}
    for k, v in fields.items():
        if k in FIELDS:
            proposed[k] = _norm_model(v) if k == "model" and v else v

    changed = proposed != {k: cur[k] for k in FIELDS}
    if name is not None and name != a["name"]:
        db.one("UPDATE agents SET name = %s, updated_at = now() WHERE id = %s RETURNING id",
               name, agent_id)
    if not changed:
        return get(agent_id)

    nxt = a["current_version"] + 1
    db.one("""INSERT INTO agent_versions (agent_id, version, model, system, description,
                                          tools, metadata, permissions, sandbox)
              VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING agent_id""",
           agent_id, nxt, json.dumps(proposed["model"]), proposed["system"],
           proposed["description"], json.dumps(proposed["tools"] or []),
           json.dumps(proposed["metadata"] or {}),
           json.dumps(proposed["permissions"] or {}),
           json.dumps(proposed["sandbox"] or {}))
    db.one("""UPDATE agents SET current_version = %s, updated_at = now()
              WHERE id = %s RETURNING id""", nxt, agent_id)
    return get(agent_id)


def versions(agent_id: str, *, limit: int = 20, after: str | None = None,
             order: str = "desc") -> dict:
    """Immutable history, newest first. Keyed on created_at like every other
    list, so one cursor implementation covers all of them."""
    keyset, args = cursor.where(order, after, tie="version")
    rows = db.q(f"""SELECT agent_id, version, model, system, description, tools,
                           metadata, permissions, sandbox, created_at
                    FROM agent_versions WHERE agent_id = %s {keyset}
                    {cursor.order_by(order, tie="version")} LIMIT %s""",
                agent_id, *args, limit + 1)
    return cursor.page(rows, order=order, limit=limit, tie="version")


def archive(agent_id: str) -> dict | None:
    """Hides the agent from listings. Running sessions continue -- they hold a
    snapshot, so archiving cannot pull the config out from under them, and the
    reference lets them run out too."""
    return db.one("""UPDATE agents SET archived_at = now(), updated_at = now()
                     WHERE id = %s AND archived_at IS NULL RETURNING *""", agent_id)


def list_all(*, limit: int = 50, after: str | None = None, order: str = "desc",
             include_archived: bool = False, visible_to: str | None = None) -> dict:
    """`visible_to` None is everything -- the admin's view. Otherwise public agents
    and that person's own."""
    keyset, args = cursor.where(order, after)
    arch = "" if include_archived else "AND archived_at IS NULL"
    mine, margs = (("AND (visibility = 'public' OR owner = %s)", [visible_to])
                   if visible_to else ("", []))
    rows = db.q(f"""SELECT id, created_at FROM agents WHERE TRUE {arch} {mine} {keyset}
                    {cursor.order_by(order)} LIMIT %s""", *margs, *args, limit + 1)
    out = cursor.page(rows, order=order, limit=limit)
    # the page is decided on the cheap row, then hydrated: `get` is two queries
    # per agent, so paging first keeps that bounded by `limit`
    out["data"] = [get(r["id"]) for r in out["data"]]
    return out


def purge(agent_id: str) -> None:
    """Delete an agent and everything downstream of it.

    `sessions.agent_id` has no ON DELETE CASCADE on purpose -- an agent with
    live sessions should not vanish under them -- so the sessions go first and
    take their threads and events with them.

    This is a housekeeping verb, not a product one: nothing in the API routes
    to it. Tests use it so a run does not leave a thousand rows behind -- and
    since it is what the suite's teardown calls, it has to discard filesystem
    state too, or every test that runs a tool leaves a snapshot behind.
    """
    import sandbox
    for r in db.q("""SELECT fs_snapshot FROM sessions
                     WHERE agent_id = %s AND fs_snapshot IS NOT NULL""", agent_id):
        sandbox.backend().discard(r["fs_snapshot"])
    db.q("DELETE FROM sessions WHERE agent_id = %s", agent_id)
    db.q("DELETE FROM agents WHERE id = %s", agent_id)


def set_visibility(agent_id: str, visibility: str) -> None:
    db.q("UPDATE agents SET visibility = %s, updated_at = now() WHERE id = %s", visibility, agent_id)


def products() -> list[dict]:
    """The admin's live agents that are products (`metadata.product` set), newest
    per product. What the public home screen lists, and what any signed-in person may
    start a session on."""
    out: dict[str, dict] = {}
    for r in db.q("SELECT id FROM agents WHERE owner = 'admin' AND archived_at IS NULL "
                  "AND visibility = 'public' "
                  "ORDER BY updated_at DESC"):
        a = get(r["id"])
        md = (a or {}).get("metadata") or {}
        if md.get("product") and md["product"] not in out:
            out[md["product"]] = {"id": a["id"], "product": md["product"],
                                  "slug": md.get("slug"), "path": md.get("path"),
                                  "blurb": md.get("blurb") or a.get("description")}
    return list(out.values())


def is_product(agent_id: str) -> bool:
    return any(p["id"] == agent_id for p in products())


def owner_of(agent_id: str) -> str | None:
    row = db.one("SELECT owner FROM agents WHERE id = %s", agent_id)
    return row["owner"] if row else None
