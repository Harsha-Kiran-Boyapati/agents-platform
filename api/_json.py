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


def event_json(e: dict) -> dict:
    """Wire shape: flat, minimal. Storage keys stay in the row."""
    out = {"id": e["id"], "type": e["type"],
           "processed_at": _enc(e["processed_at"]) if e["processed_at"] else None}
    out.update(e.get("payload") or {})
    return out
