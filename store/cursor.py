"""Opaque cursors. The reference's are opaque and encode their request's order,
so reusing one under a different order is a 400 -- we copy both properties."""
from __future__ import annotations

import base64
import json


def encode(order: str, key) -> str:
    raw = json.dumps({"o": order, "k": key.isoformat() if hasattr(key, "isoformat") else key})
    return "page_" + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode(token: str) -> tuple[str, str]:
    body = token[5:] if token.startswith("page_") else token
    body += "=" * (-len(body) % 4)
    d = json.loads(base64.urlsafe_b64decode(body))
    return d["o"], d["k"]
