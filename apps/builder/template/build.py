"""Build the `builder` E2B template: Node 22, a C++ toolchain, and the
starter app in /home/user/app with every package already installed.

    E2B_API_KEY=... python apps/builder/template/build.py
    python apps/builder/template/build.py --dockerfile   # print, don't build

Why a template (DESIGN.md decision 5b): the default image has Node 20 and no
working path to install `better-sqlite3`, and installing packages on the first
turn costs ~10 s and a network dependency. A box started from this template
serves the starter app as soon as the platform runs the agent's start command.

Rebuild after changing anything in `starter/`. Same alias, so agents pick up
the new build on their next fresh box; kept boxes keep the files they have.
"""
from __future__ import annotations

import argparse
import pathlib

from e2b import Template

HERE = pathlib.Path(__file__).parent
ALIAS = "builder"
APP = "/home/user/app"


def template():
    return (
        Template(file_context_path=HERE, file_ignore_patterns=["node_modules", "dist", "data.db*"])
        .from_node_image("22")
        # g++/make/python3 so native packages build; iproute2 for `ss`, which
        # restart_preview uses to find the port holder; curl for checks
        .apt_install(["g++", "make", "python3", "iproute2", "curl"])
        .set_user("user")
        .copy("starter", APP, user="user")
        # the copy's `user` sets file owners, not the directory's; npm needs both
        .run_cmd(f"chown -R user:user {APP}", user="root")
        .set_workdir(APP)
        .run_cmd("npm install --no-audit --no-fund", user="user")
        # proves the native module loads and the frontend builds, at build time
        .run_cmd("node -e \"new (require('better-sqlite3'))(':memory:')\" "
                 "&& npx vite build && rm -rf dist", user="user")
        .set_workdir("/home/user")
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dockerfile", action="store_true")
    args = ap.parse_args()
    if args.dockerfile:
        print(Template.to_dockerfile(template()))
        return
    info = Template.build(template(), alias=ALIAS, cpu_count=2, memory_mb=2048,
                          on_build_logs=lambda e: print(e, flush=True))
    print(f"built {ALIAS}: {info}")


if __name__ == "__main__":
    main()
