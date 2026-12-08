"""Register Builder as an agent on the platform, over the public API.

    PLATFORM_API_TOKEN=... python apps/builder/create_agent.py http://127.0.0.1:8080
    python apps/builder/create_agent.py http://127.0.0.1:8080 --model anthropic/claude-sonnet-5.5

Builder is a consumer of the platform, like any other: an agent definition
(a system prompt, the `session` sandbox lifecycle, a dev server command) and
nothing else. The platform knows nothing about it.

Build the template once first (template/build.py). Run the worker with E2B,
and the npm registry allowed so the agent can add packages:

    PLATFORM_SANDBOX=e2b PLATFORM_SANDBOX_HOSTS=registry.npmjs.org ...
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import urllib.request

HERE = pathlib.Path(__file__).parent
# DESIGN.md decision 10: cheapest model that built a working app with the
# file tools and checked its own API; ~1¢ a build.
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"

# What the platform runs in the background whenever it starts a box for the
# session: the starter app from the template on the first turn, the last
# turn's app on a box restarted from a snapshot. One process serves both the
# API and the frontend (template/starter/server.js).
START = "cd app && exec npm run dev > ../preview.log 2>&1"

# `builder` is built by template/build.py: Node 22, a C++ toolchain, and the
# starter app with its packages installed.
# `save`: after each turn the platform keeps a version of `app/` (leaving out packages,
# build output and the database), which gives History: download and revert. After a
# revert it runs `after` so the packages match the restored package.json.
SAVE = {"dir": "app",
        "exclude": ["node_modules", "dist", "data.db", "data.db-shm", "data.db-wal", ".vite"],
        "after": "cd app && npm install --no-audit --no-fund > /dev/null 2>&1; true"}
SANDBOX = {"lifecycle": "session", "port": 3000, "start": START, "idle_seconds": 600,
           "template": "builder", "save": SAVE}


def definition(model: str) -> dict:
    return {
        "name": "Builder",
        "description": "Builds a small Vite + React web app from a chat, with a live preview.",
        "model": model,
        "system": (HERE / "system_prompt.md").read_text(),
        "sandbox": SANDBOX,
        # the home screen's card (DESIGN.md decision 11a)
        "metadata": {"product": "Builder", "slug": "builder", "path": "/builder",
                     "blurb": "Describe a small web app. It's built with a real backend and "
                              "database in a sandbox while you watch, and you can keep changing it."},
        # bash is always there; restart_preview comes with the sandbox config
        "tools": ["write_file", "edit_file"],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base", help="platform URL, e.g. http://127.0.0.1:8080")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    args = ap.parse_args()
    req = urllib.request.Request(
        args.base.rstrip("/") + "/v1/agents", method="POST",
        data=json.dumps(definition(args.model)).encode(),
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {os.environ['PLATFORM_API_TOKEN']}"}
                    if os.environ.get("PLATFORM_API_TOKEN") else {})})
    with urllib.request.urlopen(req) as r:
        a = json.loads(r.read())
    print(f"created {a['id']} ({a['name']}, version {a['version']}, model {a['model']['id']})")


if __name__ == "__main__":
    main()
