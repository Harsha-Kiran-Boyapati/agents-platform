"""Apps that run as their own services next to the API (apps/coach, apps/logit), for the
home screen's cards.

A product card used to mean an admin agent with `metadata.product` set (agents.products()).
That covers Builder, whose agent is public. An app with its own service may keep its agent
private, or have none at all, and still needs a card: those are listed in apps/apps.json.
An agent product with the same slug wins, so an app is never shown twice.
"""
import json
import pathlib

FILE = pathlib.Path(__file__).resolve().parent.parent / "apps" / "apps.json"
FIELDS = ("slug", "product", "path", "blurb")


def listed(path: pathlib.Path = FILE) -> list[dict]:
    """The apps file's entries, as product cards. A missing or broken file is no cards,
    never a broken home screen."""
    try:
        rows = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and all(isinstance(r.get(k), str) and r[k] for k in ("slug", "product", "path")):
            out.append({"id": f"app:{r['slug']}", **{k: r.get(k) for k in FIELDS}})
    return out


def merge(agent_products: list[dict], apps: list[dict]) -> list[dict]:
    taken = {p.get("slug") for p in agent_products if p.get("slug")}
    return list(agent_products) + [a for a in apps if a["slug"] not in taken]
