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
EXTENSION_CONFIGS = {"toc": {"permalink": "#", "permalink_class": "anchor",
                             "permalink_title": "Link to this section"}}

# A page needs this many sections before an "On this page" list is worth showing.
MIN_TOC = 3


def _plain(title: str) -> str:
    """A title as text: the backticks of inline code removed."""
    return title.replace("`", "")


def _inline(title: str) -> str:
    """A title as HTML: escaped, with `code` spans rendered rather than shown raw."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(title))


def _title(text: str, fallback: str) -> str:
    m = re.search(r"^# (.+)$", text, re.M)
    return m.group(1).strip() if m else fallback


def _pages() -> list[dict]:
    pages = []
    for src, slug, title, blurb in PAGES:
        pages.append({"src": src, "slug": slug, "title": title, "blurb": blurb,
                      "group": "Start here", "num": ""})
    for p in sorted((ROOT / ADR_DIR).glob("*.md")):
        text = p.read_text()
        num = re.match(r"(\d+)", p.stem)
        # ADR titles lead with their number in the file; the nav shows it as a gutter
        title = re.sub(r"^ADR[- ]?\d+[:.\- ]+", "", _title(text, p.stem))
        pages.append({"src": f"{ADR_DIR}/{p.name}", "slug": f"adr/{p.stem}",
                      "title": title, "blurb": "", "group": "Decisions",
                      "num": num.group(1).lstrip("0").rjust(2, "0") if num else ""})
    return pages


CSS = """
:root { color-scheme: light dark;
        --bg:#fff; --fg:#1f2328; --muted:#59636e; --line:#d1d9e0; --soft:#f6f8fa;
        --link:#0969da; --tint:#ddf4ff; --head:56px; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#0d1117; --fg:#e6edf3; --muted:#9198a1; --line:#30363d; --soft:#151b23;
          --link:#4493f8; --tint:#102a4c; } }
* { box-sizing: border-box; }
html { scroll-padding-top: calc(var(--head) + 16px); }
body { margin:0; background:var(--bg); color:var(--fg); -webkit-font-smoothing:antialiased;
  font:16px/1.7 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
a { color:var(--link); text-decoration:none; } a:hover { text-decoration:underline; }

header { display:flex; align-items:center; gap:12px; height:var(--head); padding:0 24px;
  border-bottom:1px solid var(--line); position:sticky; top:0; z-index:5;
  background:color-mix(in srgb, var(--bg) 88%, transparent); backdrop-filter:blur(8px); }
header .brand { font-weight:650; color:var(--fg); }
header .sub { color:var(--muted); }
header .app { margin-left:auto; font-size:14px; font-weight:550; padding:6px 12px;
  border:1px solid var(--line); border-radius:8px; color:var(--fg); }
header .app:hover { background:var(--soft); text-decoration:none; }
#menu, .menu { display:none; }

.layout { display:grid; grid-template-columns:268px minmax(0,1fr) 220px;
  max-width:1360px; margin:0 auto; }
nav, aside { position:sticky; top:var(--head); align-self:start;
  max-height:calc(100vh - var(--head)); overflow-y:auto; font-size:14px; }
nav { padding:24px 16px 40px 24px; border-right:1px solid var(--line); }
nav h4 { margin:22px 0 6px 8px; font-size:11.5px; text-transform:uppercase;
  letter-spacing:.07em; color:var(--muted); font-weight:650; } nav h4:first-child { margin-top:0; }
nav a { display:flex; gap:10px; align-items:baseline; padding:5px 8px; margin:1px 0;
  color:var(--fg); border-radius:6px; line-height:1.4; }
nav a:hover { background:var(--soft); text-decoration:none; }
nav a.on { background:var(--tint); color:var(--link); font-weight:600; }
nav a .n { flex:none; width:1.6em; color:var(--muted); font-variant-numeric:tabular-nums;
  font-size:12px; } nav a.on .n { color:inherit; }
nav code { font-size:12px; padding:.05em .3em; }
aside { padding:28px 20px 40px 8px; }
aside h4 { margin:0 0 8px; font-size:11.5px; text-transform:uppercase; letter-spacing:.07em;
  color:var(--muted); font-weight:650; }
aside a { display:block; padding:3px 0 3px 12px; color:var(--muted); line-height:1.4;
  border-left:2px solid var(--line); } aside a:hover { color:var(--fg); text-decoration:none;
  border-left-color:var(--link); }
main { padding:36px 48px 96px; min-width:0; }
article { max-width:760px; }
article h1 { font-size:34px; line-height:1.2; margin:0 0 20px; letter-spacing:-.02em; }
article h2 { font-size:23px; line-height:1.3; margin:48px 0 14px; padding-bottom:8px;
  border-bottom:1px solid var(--line); letter-spacing:-.01em; }
article h3 { font-size:18px; margin:32px 0 8px; }
article h4 { font-size:16px; margin:24px 0 6px; }
article h1:first-child + p { font-size:18px; color:var(--muted); line-height:1.6; }
.anchor { margin-left:8px; color:var(--muted); font-weight:400; opacity:0; }
h1:hover .anchor, h2:hover .anchor, h3:hover .anchor, h4:hover .anchor,
.anchor:focus { opacity:.8; }
article li { margin:3px 0; } article li > p { margin:4px 0; }
code { font:13px ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
  background:var(--soft); border:1px solid var(--line); padding:.05em .3em;
  border-radius:5px; word-break:break-word; }
h1 code, h2 code, h3 code { font-size:.85em; }
pre { background:var(--soft); border:1px solid var(--line); border-radius:10px;
  padding:16px 18px; overflow-x:auto; line-height:1.5; margin:20px 0; }
pre code { background:none; border:0; padding:0; border-radius:0; white-space:pre;
  word-break:normal; font-size:13px; }
.tscroll { overflow-x:auto; margin:22px 0; border:1px solid var(--line); border-radius:10px; }
table { border-collapse:collapse; font-size:14.5px; width:100%; }
th, td { padding:9px 14px; text-align:left; vertical-align:top;
  border-top:1px solid var(--line); }
tr:first-child th, tr:first-child td { border-top:0; }
th { background:var(--soft); font-size:13px; font-weight:650; white-space:nowrap; }
td code { white-space:nowrap; }
tbody tr:nth-child(even) td { background:color-mix(in srgb, var(--soft) 50%, transparent); }
blockquote { margin:22px 0; padding:4px 18px; border-left:4px solid var(--link);
  background:var(--soft); border-radius:0 10px 10px 0; }
blockquote p { margin:10px 0; }
hr { border:0; border-top:1px solid var(--line); margin:36px 0; }
.unpublished { color:var(--muted); border-bottom:1px dotted var(--muted); cursor:help; }

.hero { padding:8px 0 4px; }
.eyebrow { font-size:12px; text-transform:uppercase; letter-spacing:.09em; font-weight:650;
  color:var(--link); margin:0 0 10px; }
.cards { display:grid; grid-template-columns:repeat(2, minmax(0,1fr)); gap:14px; margin:20px 0; }
.card { display:block; border:1px solid var(--line); border-radius:12px; padding:16px 20px;
  color:var(--fg); transition:border-color .15s, transform .15s; }
.card:hover { border-color:var(--link); text-decoration:none; transform:translateY(-1px); }
.card b { display:block; font-size:17px; color:var(--link); margin-bottom:4px; }
.card span { color:var(--muted); font-size:14.5px; line-height:1.55; display:block; }

.pager { display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-top:64px; }
.pager a { display:block; border:1px solid var(--line); border-radius:12px; padding:12px 18px;
  color:var(--fg); } .pager a:hover { border-color:var(--link); text-decoration:none; }
.pager small { display:block; color:var(--muted); font-size:12px; text-transform:uppercase;
  letter-spacing:.07em; } .pager a.next { text-align:right; grid-column:2; }
.pager b { color:var(--link); font-weight:600; }

@media (max-width: 1180px) {
  .layout { grid-template-columns:260px minmax(0,1fr); } aside { display:none; }
  main { padding:32px 36px 80px; } }
@media (max-width: 820px) {
  header { padding:0 16px; gap:8px; } header .sub { display:none; }
  header .brand, header .app { white-space:nowrap; } header .app { padding:6px 10px; margin-left:0; }
  .menu { margin-left:auto; font-size:14px; font-weight:550; padding:6px 12px;
    display:inline-block;
    border:1px solid var(--line); border-radius:8px; cursor:pointer; user-select:none; }
  .layout { display:block; }
  nav { display:none; position:static; max-height:none; border-right:0;
    border-bottom:1px solid var(--line); padding:12px 16px 20px; }
  #menu:checked ~ .layout nav { display:block; }
  main { padding:24px 16px 64px; } article h1 { font-size:28px; }
  .cards, .pager { grid-template-columns:1fr; } .pager a.next { grid-column:1; }
  th { white-space:normal; } }
"""


def _shell(*, title: str, body: str, nav: str, toc: str, base: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="{ROBOTS}">
<meta name="color-scheme" content="light dark">
<title>{html.escape(_plain(title))} · Agents platform docs</title>
<style>{CSS}</style></head><body>
<input type="checkbox" id="menu">
<header><a class="brand" href="{base}/">Agents platform</a><span class="sub">documentation</span>
<label class="menu" for="menu">Menu</label>
<a class="app" href="/">Open the app &rarr;</a></header>
<div class="layout"><nav>{nav}</nav><main><article>
{body}
</article></main>{toc}</div></body></html>
"""


def _nav(pages: list[dict], current: str | None, base: str) -> str:
    out, group = [], None
    for p in pages:
        if p["group"] != group:
            group = p["group"]
            out.append(f"<h4>{html.escape(group)}</h4>")
        on = ' class="on"' if p["slug"] == current else ""
        num = f'<span class="n">{p["num"]}</span>' if p["num"] else ""
        out.append(f'<a{on} href="{base}/{p["slug"]}/">{num}<span>{_inline(p["title"])}</span></a>')
    return "\n".join(out)


def _toc(sections: list[tuple[str, str]]) -> str:
    """The right-hand "On this page" list, for a page with enough sections."""
    if len(sections) < MIN_TOC:
        return ""
    links = "\n".join(f'<a href="#{i}">{html.escape(_plain(n))}</a>' for i, n in sections)
    return f"<aside><h4>On this page</h4>\n{links}</aside>"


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


# the hand-written "Contents" list some pages open with: the page's own "On this page"
# list replaces it, and it would only say everything twice
_CONTENTS = re.compile(r"<p><strong>Contents</strong></p>\s*<ol>.*?</ol>\s*(<hr ?/?>)?", re.S)


def _render(text: str, *, src: str, by_src: dict[str, dict], base: str) -> tuple[str, str]:
    """The page body, and its "On this page" list."""
    md = markdown.Markdown(extensions=EXTENSIONS, extension_configs=EXTENSION_CONFIGS)
    body = md.convert(text)
    body = _rewrite_links(body, src=src, by_src=by_src, base=base)
    sections = [(t["id"], t["name"]) for top in md.toc_tokens
                for t in ([top] if top["level"] == 2 else top["children"]) if t["level"] == 2]
    toc = _toc(sections)
    if toc:
        body = _CONTENTS.sub("", body, count=1)
    # `a \| b` is how a pipe is written inside a table cell; GitHub drops the backslash
    # when it renders, this library leaves it, so it would show on the page
    body = re.sub(r"(?<!<pre>)<code>(.*?)</code>",
                  lambda m: "<code>" + m.group(1).replace("\\|", "|") + "</code>", body)
    # a wide table scrolls on its own instead of widening the page
    body = body.replace("<table>", '<div class="tscroll"><table>').replace("</table>", "</table></div>")
    return body, toc


def _pager(pages: list[dict], i: int, base: str) -> str:
    def link(p, cls, label):
        return (f'<a class="{cls}" href="{base}/{p["slug"]}/"><small>{label}</small>'
                f'<b>{_inline(p["title"])}</b></a>')
    prev = link(pages[i - 1], "prev", "Previous") if i > 0 else "<span></span>"
    nxt = link(pages[i + 1], "next", "Next") if i < len(pages) - 1 else ""
    return f'<div class="pager">{prev}{nxt}</div>'


def _index(pages: list[dict], base: str) -> str:
    cards = "\n".join(
        f'<a class="card" href="{base}/{p["slug"]}/"><b>{html.escape(p["title"])}</b>'
        f'<span>{html.escape(p["blurb"])}</span></a>'
        for p in pages if p["group"] == "Start here")
    adrs = [p for p in pages if p["group"] == "Decisions"]
    return f"""<div class="hero"><p class="eyebrow">Documentation</p>
<h1>Agents platform</h1>
<p>A runtime that runs agents as data: an agent is a row, a session is a run, and an
append-only event log is the only store.</p></div>
<p>A client posts a message; the platform calls a model, lets it run shell commands in
an isolated sandbox, and appends everything that happens to the log, which clients read
back. It is built to the behaviour of Claude Managed Agents and does not depend on it.
Access to the running platform is by invitation.</p>
<h2>Read</h2>
<div class="cards">
{cards}
<a class="card" href="{base}/{adrs[0]["slug"]}/"><b>Decisions</b>
<span>Why it is the way it is: {len(adrs)} numbered records of the choices that were hard to reverse.</span></a>
</div>"""


def build(out: pathlib.Path, base: str = "/docs") -> list[str]:
    """Write the site to `out`. Returns the slugs written, for the tests."""
    base = base.rstrip("/")
    pages = _pages()
    by_src = {p["src"]: p for p in pages}
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    for i, p in enumerate(pages):
        text = (ROOT / p["src"]).read_text()
        body, toc = _render(text, src=p["src"], by_src=by_src, base=base)
        dest = out / p["slug"] / "index.html"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(_shell(title=p["title"], body=body + _pager(pages, i, base),
                               base=base, toc=toc, nav=_nav(pages, p["slug"], base)))
    (out / "index.html").write_text(_shell(
        title="Agents platform", body=_index(pages, base), base=base, toc="",
        nav=_nav(pages, None, base)))
    return [p["slug"] for p in pages]


if __name__ == "__main__":
    target = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs_dist"
    slugs = build(target, sys.argv[2] if len(sys.argv) > 2 else "/docs")
    print(f"docs: {len(slugs)} pages -> {target}")
