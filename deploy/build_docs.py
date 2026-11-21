"""Render the public documentation to static HTML.

    python deploy/build_docs.py                 # -> docs_dist/
    python deploy/build_docs.py /tmp/site /docs # output directory, URL prefix

Run at image build (see the Dockerfile) and served by the app at /docs, outside the
token: only /v1 is guarded. So what this publishes is public, and the list below is
a decision, not a convenience. The journals (REFERENCE, SANDBOX-CONTRACTS, TEMPORAL,
RUNTIME, UI, ...) are deliberately not on it: they are working notes, and some name
the machine and its owner.

No JavaScript and no external assets: one inline stylesheet, so a page works with
nothing else loaded.
"""
from __future__ import annotations

import html
import pathlib
import posixpath
import re
import shutil
import sys

import markdown

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Search engines are told not to index the site. Public to read, not advertised;
# change this if that is not what is wanted.
ROBOTS = "noindex"

# (source, slug, title shown in the nav, one line for the index)
PAGES = [
    ("docs/ARCHITECTURE.md", "architecture", "Architecture",
     "How the platform works as built: processes, the turn loop, the sandbox "
     "lifecycle, failure and recovery, cost, and what it cannot do yet."),
    ("docs/API.md", "api", "API reference",
     "Every endpoint, table and wire shape, and where this diverges from the "
     "reference it is modelled on."),
    ("CONTEXT.md", "glossary", "Glossary",
     "What each word means here: agent, session, thread, turn, event, projection."),
    ("docs/ACCEPTANCE.md", "acceptance", "What \"done\" means",
     "The eight checks that define working, and the results against the live "
     "deployment."),
]
ADR_DIR = "docs/adr"

EXTENSIONS = ["tables", "fenced_code", "toc", "sane_lists"]


def _title(text: str, fallback: str) -> str:
    m = re.search(r"^# (.+)$", text, re.M)
    return m.group(1).strip() if m else fallback


def _pages() -> list[dict]:
    pages = []
    for src, slug, title, blurb in PAGES:
        pages.append({"src": src, "slug": slug, "title": title, "blurb": blurb,
                      "group": "Start here"})
    for p in sorted((ROOT / ADR_DIR).glob("*.md")):
        text = p.read_text()
        pages.append({"src": f"{ADR_DIR}/{p.name}", "slug": f"adr/{p.stem}",
                      "title": _title(text, p.stem), "blurb": "", "group": "Decisions"})
    return pages


CSS = """
:root { --bg:#fff; --fg:#1f2328; --muted:#59636e; --line:#d1d9e0; --soft:#f6f8fa;
        --link:#0969da; --accent:#1f2328; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#0d1117; --fg:#e6edf3; --muted:#9198a1; --line:#30363d; --soft:#151b23;
          --link:#4493f8; --accent:#e6edf3; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--fg);
  font:16px/1.65 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
a { color:var(--link); text-decoration:none; } a:hover { text-decoration:underline; }
header { display:flex; align-items:center; gap:12px; padding:12px 20px;
  border-bottom:1px solid var(--line); position:sticky; top:0; background:var(--bg); z-index:2; }
header .brand { font-weight:650; color:var(--fg); }
header .sub { color:var(--muted); }
header .app { margin-left:auto; font-size:14px; }
.layout { display:grid; grid-template-columns:240px minmax(0,1fr); max-width:1180px; margin:0 auto; }
nav { padding:20px; border-right:1px solid var(--line); font-size:14px; }
nav h4 { margin:18px 0 6px; font-size:12px; text-transform:uppercase; letter-spacing:.04em;
  color:var(--muted); font-weight:600; } nav h4:first-child { margin-top:0; }
nav a { display:block; padding:3px 0; color:var(--fg); }
nav a.on { color:var(--link); font-weight:600; }
main { padding:28px 40px 80px; min-width:0; }
article h1 { font-size:30px; line-height:1.25; margin:0 0 16px; }
article h2 { font-size:22px; margin:40px 0 12px; padding-bottom:6px; border-bottom:1px solid var(--line); }
article h3 { font-size:17px; margin:28px 0 8px; }
article p, article li { max-width:76ch; }
code { font:13px/1.4 ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
  background:var(--soft); padding:.15em .4em; border-radius:5px; }
pre { background:var(--soft); border:1px solid var(--line); border-radius:8px; padding:14px 16px;
  overflow-x:auto; line-height:1.45; }
pre code { background:none; padding:0; border-radius:0; white-space:pre; }
.tscroll { overflow-x:auto; margin:16px 0; }
table { border-collapse:collapse; font-size:14.5px; }
th, td { border:1px solid var(--line); padding:6px 12px; text-align:left; vertical-align:top; }
th { background:var(--soft); }
blockquote { margin:16px 0; padding:2px 16px; border-left:4px solid var(--line); color:var(--muted); }
hr { border:0; border-top:1px solid var(--line); margin:32px 0; }
.unpublished { color:var(--muted); border-bottom:1px dotted var(--muted); cursor:help; }
.cards { display:grid; gap:12px; margin:20px 0; }
.card { border:1px solid var(--line); border-radius:10px; padding:14px 18px; }
.card a { font-weight:600; font-size:17px; } .card p { margin:4px 0 0; color:var(--muted); }
@media (max-width: 820px) {
  .layout { display:block; } nav { border-right:0; border-bottom:1px solid var(--line); }
  main { padding:20px 18px 60px; } }
"""


def _shell(*, title: str, body: str, nav: str, base: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="{ROBOTS}">
<title>{html.escape(title)} · Agents platform docs</title>
<style>{CSS}</style></head><body>
<header><a class="brand" href="{base}/">Agents platform</a><span class="sub">documentation</span>
<a class="app" href="/">Open the app &rarr;</a></header>
<div class="layout"><nav>{nav}</nav><main><article>
{body}
</article></main></div></body></html>
"""


def _nav(pages: list[dict], current: str | None, base: str) -> str:
    out, group = [], None
    for p in pages:
        if p["group"] != group:
            group = p["group"]
            out.append(f"<h4>{html.escape(group)}</h4>")
        on = ' class="on"' if p["slug"] == current else ""
        # ADR titles lead with their number in the file; the nav reads better without
        label = re.sub(r"^ADR[- ]?\d+[:.\- ]+", "", p["title"])
        out.append(f'<a{on} href="{base}/{p["slug"]}/">{html.escape(label)}</a>')
    return "\n".join(out)


_HREF = re.compile(r'<a href="([^"]*)"([^>]*)>(.*?)</a>', re.S)


def _rewrite_links(body: str, *, src: str, by_src: dict[str, dict], base: str) -> str:
    """Point links between published pages at each other, and turn a link to anything
    that is not on the site into plain text -- a dead link is worse than none."""
    def fix(m):
        href, rest, text = m.group(1), m.group(2), m.group(3)
        if href.startswith(("http://", "https://", "mailto:", "#", "/")):
            return m.group(0)
        path, _, frag = href.partition("#")
        target = posixpath.normpath(posixpath.join(posixpath.dirname(src), path))
        page = by_src.get(target)
        if page is None:
            return (f'<span class="unpublished" title="not part of the public '
                    f'documentation">{text}</span>')
        return f'<a href="{base}/{page["slug"]}/{"#" + frag if frag else ""}"{rest}>{text}</a>'
    return _HREF.sub(fix, body)


def _render(text: str, *, src: str, by_src: dict[str, dict], base: str) -> str:
    body = markdown.markdown(text, extensions=EXTENSIONS)
    body = _rewrite_links(body, src=src, by_src=by_src, base=base)
    # a wide table scrolls on its own instead of widening the page
    return body.replace("<table>", '<div class="tscroll"><table>').replace("</table>", "</table></div>")


def _index(pages: list[dict], base: str) -> str:
    cards = "\n".join(
        f'<div class="card"><a href="{base}/{p["slug"]}/">{html.escape(p["title"])}</a>'
        f'<p>{html.escape(p["blurb"])}</p></div>'
        for p in pages if p["group"] == "Start here")
    return f"""<h1>Agents platform</h1>
<p>A runtime that runs agents as data: an agent is a row, a session is a run, and an
append-only event log is the only store.</p>
<p>A client posts a message; the platform calls a model, lets it run shell commands in
an isolated sandbox, and appends everything that happens to the log, which clients read
back. It is built to the behaviour of Claude Managed Agents and does not depend on it.
Access to the running platform is by invitation.</p>
<h2>Read</h2>
<div class="cards">
{cards}
<div class="card"><a href="{base}/adr/0001-the-log-is-the-only-store/">Decisions</a>
<p>Why it is the way it is: numbered records of the choices that were hard to reverse.</p></div>
</div>"""


def build(out: pathlib.Path, base: str = "/docs") -> list[str]:
    """Write the site to `out`. Returns the slugs written, for the tests."""
    base = base.rstrip("/")
    pages = _pages()
    by_src = {p["src"]: p for p in pages}
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    for p in pages:
        text = (ROOT / p["src"]).read_text()
        body = _render(text, src=p["src"], by_src=by_src, base=base)
        dest = out / p["slug"] / "index.html"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(_shell(title=p["title"], body=body, base=base,
                               nav=_nav(pages, p["slug"], base)))
    (out / "index.html").write_text(_shell(
        title="Agents platform", body=_index(pages, base), base=base,
        nav=_nav(pages, None, base)))
    return [p["slug"] for p in pages]


if __name__ == "__main__":
    target = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs_dist"
    slugs = build(target, sys.argv[2] if len(sys.argv) > 2 else "/docs")
    print(f"docs: {len(slugs)} pages -> {target}")
