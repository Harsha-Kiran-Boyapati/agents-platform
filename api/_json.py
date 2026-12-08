from datetime import datetime
from starlette.responses import JSONResponse


def _enc(o):
    if isinstance(o, datetime):
        return o.isoformat().replace("+00:00", "Z")
    raise TypeError(type(o))


class J(JSONResponse):
    def render(self, content) -> bytes:
        import json
        return json.dumps(content, default=_enc).encode()


# Storage keys the wire has no use for. `sandbox_id` is the clearest case: no
# endpoint accepts one, so a consumer can do nothing with it, and which id a
# backend minted is our business. The reference exposes no sandbox at all --
# what it exposes is `resources`, the things mounted INTO a session.
INTERNAL = ("sandbox_id", "fs_snapshot", "sandbox_instance")


def session_json(s: dict) -> dict:
    """A session as a consumer sees it.

    The state of a sandbox is its filesystem and nothing else, so there is no
    sandbox to name -- only a session that does or does not still have its files.
    """
    return {k: v for k, v in s.items() if k not in INTERNAL}


def event_json(e: dict) -> dict:
    """Wire shape: flat, minimal. Storage keys stay in the row."""
    out = {"id": e["id"], "type": e["type"],
           "processed_at": _enc(e["processed_at"]) if e["processed_at"] else None}
    out.update(e.get("payload") or {})
    return out
