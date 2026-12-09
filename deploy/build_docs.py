"""Render the public documentation to static HTML.

    python deploy/build_docs.py                 # -> docs_dist/
    python deploy/build_docs.py /tmp/site /docs # output directory, URL prefix

Run at image build (see the Dockerfile) and served by the app at /docs, outside the
token: only /v1 is guarded. So what this publishes is public, and the list below is
a decision, not a convenience. The site's pages live in `docs/site/`, written for
people using the platform. The journals (ARCHITECTURE, REFERENCE, SANDBOX-CONTRACTS,
TEMPORAL, RUNTIME, UI, ...) are deliberately not on it: they are working notes, and
some name the machine and its owner.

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

SITE = "docs/site"
# (group, source, slug, title shown in the nav, one line for the index)
PAGES = [
    ("Get started", f"{SITE}/quickstart.md", "quickstart", "Quickstart",
     "Create an agent, start a session and stream its events in five minutes."),
    ("Get started", f"{SITE}/apps.md", "apps", "Apps on the platform",
     "Builder and the other apps built on the API, and how to build your own."),
    ("Concepts", f"{SITE}/concepts.md", "concepts", "Agents and sessions",
     "Versions, overrides, turns, stop reasons, permissions and budgets."),
    ("Concepts", f"{SITE}/events.md", "events", "Events and streaming",
     "The event log, every event type, and how to tail it live."),
    ("Concepts", f"{SITE}/sandboxes.md", "sandboxes", "Sandboxes",
     "Where commands run, what persists, and keeping an app up between turns."),
    ("Concepts", f"{SITE}/access.md", "access", "Access and limits",
     "Signing in, who can read and change what, spending limits and errors."),
    ("Reference", f"{SITE}/api.md", "api", "API reference",
     "Every endpoint, its fields and what it returns."),
    ("Reference", f"{SITE}/architecture.md", "architecture", "How it works",
     "The system behind the API: the turn loop, recovery and cost accounting."),
]
ADR_DIR = "docs/adr"

EXTENSIONS = ["tables", "fenced_code", "codehilite", "toc", "sane_lists"]
EXTENSION_CONFIGS = {
    "toc": {"permalink": "#", "permalink_class": "anchor",
            "permalink_title": "Link to this section"},
    # classes, not inline styles: the colours live in the stylesheet with the rest.
    # Without Pygments installed this degrades to plain code blocks.
    "codehilite": {"css_class": "hl", "guess_lang": False},
}

# A page needs this many sections before an "On this page" list is worth showing.
MIN_TOC = 3


def _plain(title: str) -> str:
    """A title as text: the backticks of inline code removed."""
    return title.replace("`", "")


def _inline(title: str) -> str:
    """A title as HTML: escaped, with `code` spans rendered rather than shown raw."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(title))


def _front(text: str) -> tuple[dict, str]:
    """`key: value` front matter between `---` lines, and the rest. Some ADRs carry
    their status this way; left in, it renders as a rule and a stray line of text."""
    m = re.match(r"---\n(.*?)\n---\n+", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        if v:
            meta[k.strip()] = v.strip()
    return meta, text[m.end():]


def _title(text: str, fallback: str) -> str:
    m = re.search(r"^# (.+)$", text, re.M)
    return m.group(1).strip() if m else fallback


def _pages() -> list[dict]:
    pages = []
    for group, src, slug, title, blurb in PAGES:
        pages.append({"src": src, "slug": slug, "title": title, "blurb": blurb,
                      "group": group, "num": ""})
    for p in sorted((ROOT / ADR_DIR).glob("*.md")):
        _, text = _front(p.read_text())
        num = re.match(r"(\d+)", p.stem)
        # ADR titles lead with their number in the file; the nav shows it as a gutter
        title = re.sub(r"^ADR[- ]?\d+[:.\- ]+", "", _title(text, p.stem))
        pages.append({"src": f"{ADR_DIR}/{p.name}", "slug": f"adr/{p.stem}",
                      "title": title, "blurb": "", "group": "Decisions",
                      "num": num.group(1).lstrip("0").rjust(2, "0") if num else ""})
    return pages


CSS = """
:root { color-scheme: light dark;
  --bg:#ffffff; --fg:#0f172a; --body:#334155; --muted:#64748b; --faint:#94a3b8;
  --line:#e5e7eb; --soft:#f8fafc; --soft2:#f1f5f9;
  --accent:#4f46e5; --accent-soft:#eef2ff; --accent-line:#c7d2fe;
  --code-bg:#0d1117; --code-fg:#e6edf3; --code-line:#1f2937;
  --get:#047857; --get-bg:#ecfdf5; --post:#1d4ed8; --post-bg:#eff6ff;
  --del:#b91c1c; --del-bg:#fef2f2;
  --head:60px; --radius:10px;
  --sans: "Inter", ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  --mono: ui-monospace, "SF Mono", SFMono-Regular, "JetBrains Mono", Menlo, Consolas, monospace; }
@media (prefers-color-scheme: dark) { :root {
  --bg:#0b0f17; --fg:#f1f5f9; --body:#c4cdd9; --muted:#8f9bad; --faint:#5f6b7d;
  --line:#1c2433; --soft:#0f1520; --soft2:#141b28;
  --accent:#8b93ff; --accent-soft:#171b36; --accent-line:#33397a;
  --code-bg:#070a10; --code-line:#1c2433;
  --get:#34d399; --get-bg:#05261d; --post:#7cb1ff; --post-bg:#0b1f40;
  --del:#fb8a8a; --del-bg:#2c1013; } }

* { box-sizing:border-box; }
html { scroll-padding-top:calc(var(--head) + 20px); -webkit-text-size-adjust:100%; }
body { margin:0; background:var(--bg); color:var(--body); font:15.5px/1.7 var(--sans);
  -webkit-font-smoothing:antialiased; -moz-osx-font-smoothing:grayscale; }
a { color:var(--accent); text-decoration:none; }
a:hover { text-decoration:underline; text-underline-offset:3px; }
::selection { background:var(--accent-soft); }

/* header */
header { position:sticky; top:0; z-index:10; height:var(--head); display:flex;
  align-items:center; gap:32px; padding:0 28px; border-bottom:1px solid var(--line);
  background:color-mix(in srgb, var(--bg) 86%, transparent);
  backdrop-filter:saturate(180%) blur(12px); -webkit-backdrop-filter:saturate(180%) blur(12px); }
.brand { display:flex; align-items:center; gap:10px; color:var(--fg); font-weight:650;
  font-size:15px; letter-spacing:-.01em; white-space:nowrap; }
.brand:hover { text-decoration:none; }
.brand .mark { width:22px; height:22px; border-radius:6px; flex:none;
  background:linear-gradient(135deg, #6366f1 0%, #8b5cf6 55%, #ec4899 100%); }
.brand .tag { font-weight:500; color:var(--muted); padding-left:10px; margin-left:2px;
  border-left:1px solid var(--line); }
header .links { display:flex; gap:24px; font-size:14px; }
header .links a { color:var(--muted); font-weight:500; }
header .links a:hover { color:var(--fg); text-decoration:none; }
header .app { margin-left:auto; font-size:13.5px; font-weight:600; padding:7px 14px;
  border-radius:8px; background:var(--fg); color:var(--bg); white-space:nowrap; }
header .app:hover { text-decoration:none; opacity:.86; }
#menu, .menu { display:none; }

/* layout */
.layout { display:grid; grid-template-columns:264px minmax(0,1fr) 224px;
  max-width:1440px; margin:0 auto; }
nav, aside { position:sticky; top:var(--head); align-self:start;
  max-height:calc(100vh - var(--head)); overflow-y:auto; overscroll-behavior:contain; }
nav { padding:30px 18px 48px 28px; font-size:14px; }
nav h4 { margin:28px 0 6px; font-size:12.5px; font-weight:600; color:var(--fg); }
nav h4:first-child { margin-top:0; }
nav a { display:flex; gap:10px; align-items:baseline; padding:5px 10px; margin:1px 0 1px -10px;
  color:var(--muted); border-radius:7px; line-height:1.45; }
nav a:hover { color:var(--fg); background:var(--soft2); text-decoration:none; }
nav a.on { color:var(--accent); background:var(--accent-soft); font-weight:550; }
nav a .n { flex:none; width:1.4em; color:var(--faint); font:500 11.5px/1 var(--mono); }
nav a.on .n { color:inherit; }
nav code { font-size:12.5px; padding:0; background:none; border:0; color:inherit; }
aside { padding:44px 24px 48px 4px; font-size:13px; }
aside h4 { margin:0 0 10px; font-size:12.5px; font-weight:600; color:var(--fg); }
aside a { display:block; padding:4px 0 4px 14px; color:var(--muted); line-height:1.45;
  border-left:1px solid var(--line); }
aside a:hover { color:var(--fg); border-left-color:var(--fg); text-decoration:none; }

main { min-width:0; padding:48px 64px 64px; border-left:1px solid var(--line); }
article { max-width:720px; }

/* type */
article h1 { color:var(--fg); font-size:34px; line-height:1.15; font-weight:700;
  letter-spacing:-.028em; margin:0 0 14px; }
article h1 + p { font-size:18px; line-height:1.6; color:var(--muted); margin:0 0 36px; }
article h2 { color:var(--fg); font-size:22px; line-height:1.3; font-weight:650;
  letter-spacing:-.016em; margin:56px 0 14px; }
article h3 { color:var(--fg); font-size:17px; font-weight:600; margin:36px 0 10px; }
article h4 { color:var(--fg); font-size:15px; font-weight:600; margin:26px 0 8px; }
article p, article ul, article ol { margin:0 0 18px; }
article ul, article ol { padding-left:22px; }
article li { margin:6px 0; } article li > p { margin:4px 0; }
article li::marker { color:var(--faint); }
article strong { color:var(--fg); font-weight:600; }
.anchor { margin-left:8px; color:var(--faint); font-weight:400; opacity:0; }
h1:hover .anchor, h2:hover .anchor, h3:hover .anchor, h4:hover .anchor,
.anchor:focus { opacity:1; text-decoration:none; }
hr { border:0; border-top:1px solid var(--line); margin:40px 0; }

/* code */
code { font:500 .85em var(--mono); color:var(--fg); background:var(--soft2);
  border:1px solid var(--line); padding:.12em .36em; border-radius:5px; word-break:break-word; }
h1 code, h2 code, h3 code { font-size:.88em; }
a code { color:inherit; }
pre { margin:22px 0 26px; padding:18px 20px; overflow-x:auto; border-radius:var(--radius);
  background:var(--code-bg); color:var(--code-fg); border:1px solid var(--code-line);
  font:13px/1.65 var(--mono); }
pre code { background:none; border:0; padding:0; color:inherit; font:inherit;
  white-space:pre; word-break:normal; }
.hl { margin:22px 0 26px; } .hl pre { margin:0; }
.hl .c, .hl .c1, .hl .cm, .hl .ch, .hl .cs { color:#7d8799; font-style:italic; }
.hl .k, .hl .kd, .hl .kn, .hl .kc, .hl .ow { color:#ff7b72; }
.hl .s, .hl .s1, .hl .s2, .hl .sb, .hl .se, .hl .sh, .hl .si, .hl .sx, .hl .dl { color:#a5d6ff; }
.hl .nt { color:#7ee787; }
.hl .m, .hl .mi, .hl .mf { color:#79c0ff; }
.hl .nb, .hl .bp, .hl .nf, .hl .fm { color:#d2a8ff; }
.hl .nv, .hl .vg, .hl .nx { color:#ffa657; }
.hl .o, .hl .p { color:#9da7b3; }
.hl .err { color:inherit; background:none; border:0; }

/* tables */
.tscroll { overflow-x:auto; margin:22px 0 28px; border:1px solid var(--line);
  border-radius:var(--radius); }
table { border-collapse:collapse; width:100%; font-size:14px; line-height:1.55; }
th, td { padding:10px 16px; text-align:left; vertical-align:top; border-top:1px solid var(--line); }
thead th { border-top:0; background:var(--soft); color:var(--fg); font-size:12.5px;
  font-weight:600; white-space:nowrap; }
table.plain tbody tr:first-child td { border-top:0; }
td:first-child { color:var(--fg); }
td:first-child code { white-space:nowrap; }

/* callouts */
blockquote { margin:24px 0; padding:14px 18px; border-radius:var(--radius);
  background:var(--accent-soft); border:1px solid var(--accent-line); color:var(--body); }
blockquote p { margin:0; } blockquote p + p { margin-top:8px; }
blockquote p > strong:first-child { color:var(--accent); }

.unpublished { color:inherit; border-bottom:1px dotted var(--faint); cursor:help; }

/* endpoints */
h3.ep { display:flex; align-items:center; gap:10px; flex-wrap:wrap;
  font:600 15px/1.4 var(--mono); margin:44px 0 12px; padding-top:28px;
  border-top:1px solid var(--line); }
h2 + h3.ep { border-top:0; padding-top:0; margin-top:24px; }
h3.ep .path { color:var(--fg); letter-spacing:-.01em; }
.verb { font:700 11px/1 var(--mono); letter-spacing:.04em; padding:5px 7px; border-radius:6px; }
.verb.get { color:var(--get); background:var(--get-bg); }
.verb.post { color:var(--post); background:var(--post-bg); }
.verb.delete { color:var(--del); background:var(--del-bg); }

/* ADR status */
.status { display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin:0 0 30px;
  font-size:13.5px; color:var(--muted); }
.status b { font-size:11px; font-weight:650; text-transform:uppercase; letter-spacing:.07em;
  color:var(--get); background:var(--get-bg); padding:4px 10px; border-radius:99px; }

/* index */
.hero { padding:16px 0 4px; }
.eyebrow { font-size:13px; font-weight:600; color:var(--accent); margin:0 0 14px; }
article .hero h1 { font-size:46px; letter-spacing:-.038em; margin-bottom:18px; }
article .hero p.lead { font-size:19px; line-height:1.6; color:var(--muted); max-width:600px;
  margin:0 0 30px; }
.ctas { display:flex; gap:12px; flex-wrap:wrap; }
.btn { display:inline-flex; align-items:center; gap:6px; padding:10px 18px; border-radius:9px;
  font-size:14.5px; font-weight:600; border:1px solid var(--line); color:var(--fg); }
.btn:hover { text-decoration:none; background:var(--soft2); }
.btn.primary { background:var(--accent); border-color:var(--accent); color:#fff; }
.btn.primary:hover { background:var(--accent); opacity:.9; }
.label { font-size:12px; font-weight:600; color:var(--muted); text-transform:uppercase;
  letter-spacing:.08em; margin:60px 0 14px; }
.cards { display:grid; grid-template-columns:repeat(2, minmax(0,1fr)); gap:14px; }
.card { display:block; padding:18px 20px; border:1px solid var(--line); border-radius:12px;
  color:var(--body); transition:border-color .15s, box-shadow .15s; }
.card:hover { text-decoration:none; border-color:var(--accent-line);
  box-shadow:0 8px 24px -12px rgba(79,70,229,.35); }
.card b { display:block; color:var(--fg); font-size:15.5px; font-weight:600; margin-bottom:4px; }
.card span { display:block; color:var(--muted); font-size:14px; line-height:1.55; }
.feature { display:block; padding:22px 24px; border-radius:14px; color:var(--body);
  border:1px solid var(--accent-line);
  background:linear-gradient(135deg, var(--accent-soft), transparent 70%); }
.feature:hover { text-decoration:none; border-color:var(--accent); }
.feature .pill { display:inline-block; font-size:11px; font-weight:650; text-transform:uppercase;
  letter-spacing:.07em; color:var(--accent); background:var(--bg); border:1px solid var(--accent-line);
  padding:2px 8px; border-radius:99px; margin-bottom:10px; }
.feature b { display:block; color:var(--fg); font-size:20px; font-weight:650;
  letter-spacing:-.015em; margin-bottom:6px; }
.feature span:not(.pill) { display:block; color:var(--muted); font-size:15px; line-height:1.6;
  max-width:560px; }
.feature em { display:block; font-style:normal; color:var(--accent); font-weight:600;
  font-size:14px; margin-top:12px; }
.facts { display:grid; grid-template-columns:repeat(3, minmax(0,1fr));
  border:1px solid var(--line); border-radius:12px; overflow:hidden; }
.facts div { padding:18px 20px; border-left:1px solid var(--line); }
.facts div:first-child { border-left:0; }
.facts b { display:block; color:var(--fg); font-size:14.5px; font-weight:600; margin-bottom:4px; }
.facts span { display:block; color:var(--muted); font-size:13.5px; line-height:1.55; }

/* pager & footer */
.pager { display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-top:72px; }
.pager a { display:block; padding:14px 18px; border:1px solid var(--line); border-radius:12px; }
.pager a:hover { border-color:var(--accent-line); text-decoration:none; }
.pager small { display:block; color:var(--muted); font-size:12.5px; margin-bottom:2px; }
.pager b { color:var(--fg); font-weight:600; font-size:15px; }
.pager a.next { text-align:right; grid-column:2; }
footer { max-width:720px; margin-top:56px; padding-top:22px; border-top:1px solid var(--line);
  font-size:13px; color:var(--faint); display:flex; justify-content:space-between; gap:12px; }
footer a { color:var(--muted); }

@media (max-width: 1240px) {
  .layout { grid-template-columns:248px minmax(0,1fr); } aside { display:none; }
  main { padding:44px 48px 64px; } }
@media (max-width: 860px) {
  header { padding:0 16px; gap:12px; } header .links, .brand .tag { display:none; }
  .menu { display:inline-block; margin-left:auto; font-size:13.5px; font-weight:600;
    padding:6px 12px; border:1px solid var(--line); border-radius:8px; cursor:pointer;
    color:var(--fg); user-select:none; }
  header .app { margin-left:0; }
  .layout { display:block; }
  nav { display:none; position:static; max-height:none; padding:16px 20px 24px 30px;
    border-bottom:1px solid var(--line); }
  #menu:checked ~ .layout nav { display:block; }
  main { padding:30px 20px 56px; border-left:0; }
  article h1 { font-size:28px; } article .hero h1 { font-size:34px; }
  .cards, .pager, .facts { grid-template-columns:1fr; }
  .facts div { border-left:0; border-top:1px solid var(--line); }
  .facts div:first-child { border-top:0; }
  .pager a.next { grid-column:1; } th { white-space:normal; }
  table { min-width:560px; } td code { word-break:normal; } }
"""


def _shell(*, title: str, body: str, nav: str, toc: str, base: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="{ROBOTS}">
<meta name="color-scheme" content="light dark">
<title>{html.escape(_plain(title))} · Agents Platform Docs</title>
<style>{CSS}</style></head><body>
<input type="checkbox" id="menu" aria-hidden="true">
<header>
<a class="brand" href="{base}/"><span class="mark"></span>Agents Platform<span class="tag">Docs</span></a>
<div class="links"><a href="{base}/quickstart/">Quickstart</a><a href="{base}/api/">API reference</a><a href="/builder">Builder</a></div>
<label class="menu" for="menu">Menu</label>
<a class="app" href="/">Open the app</a></header>
<div class="layout"><nav>{nav}</nav><main><article>
{body}
</article>
<footer><span>Agents Platform</span><a href="{base}/">Documentation home</a></footer>
</main>{toc}</div></body></html>
"""


def _nav(pages: list[dict], current: str | None, base: str) -> str:
    home = ' class="on"' if current is None else ""
    out, group = ["<h4>Get started</h4>", f'<a{home} href="{base}/"><span>Overview</span></a>'], "Get started"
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

# `### GET /v1/agents` in the API reference: a coloured method and a monospaced path
_ENDPOINT = re.compile(r'<h3 id="([^"]+)">(GET|POST|DELETE) (/[^<]*?)(<a class="anchor".*?</a>)?</h3>', re.S)

# `| | |` -- a two-column table with no header row worth showing
_EMPTY_HEAD = re.compile(r"<table>\s*<thead>\s*<tr>(\s*<th[^>]*>\s*</th>)+\s*</tr>\s*</thead>")


def _endpoint(m) -> str:
    verb, path = m.group(2), m.group(3).strip()
    return (f'<h3 class="ep" id="{m.group(1)}"><span class="verb {verb.lower()}">{verb}</span>'
            f'<span class="path">{path}</span>{m.group(4) or ""}</h3>')


def _render(text: str, *, src: str, by_src: dict[str, dict], base: str) -> tuple[str, str]:
    """The page body, and its "On this page" list."""
    meta, text = _front(text)
    md = markdown.Markdown(extensions=EXTENSIONS, extension_configs=EXTENSION_CONFIGS)
    body = md.convert(text)
    body = _rewrite_links(body, src=src, by_src=by_src, base=base)
    body = _ENDPOINT.sub(_endpoint, body)
    body = _EMPTY_HEAD.sub('<table class="plain">', body)
    if meta.get("status"):
        state, _, note = meta["status"].partition("—")
        badge = (f'<p class="status"><b>{html.escape(state.strip())}</b>'
                 f'<span>{html.escape(note.strip())}</span></p>')
        body = body.replace("</h1>", "</h1>\n" + badge, 1)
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
    body = re.sub(r"(<table[^>]*>)", r'<div class="tscroll">\1', body)
    body = body.replace("</table>", "</table></div>")
    return body, toc


def _pager(pages: list[dict], i: int, base: str) -> str:
    def link(p, cls, label):
        return (f'<a class="{cls}" href="{base}/{p["slug"]}/"><small>{label}</small>'
                f'<b>{_inline(p["title"])}</b></a>')
    prev = link(pages[i - 1], "prev", "Previous") if i > 0 else "<span></span>"
    nxt = link(pages[i + 1], "next", "Next") if i < len(pages) - 1 else ""
    return f'<div class="pager">{prev}{nxt}</div>'


def _index(pages: list[dict], base: str) -> str:
    def cards(group):
        return "\n".join(
            f'<a class="card" href="{base}/{p["slug"]}/"><b>{html.escape(p["title"])}</b>'
            f'<span>{html.escape(p["blurb"])}</span></a>'
            for p in pages if p["group"] == group)
    adrs = [p for p in pages if p["group"] == "Decisions"]
    return f"""<div class="hero"><p class="eyebrow">Documentation</p>
<h1>Agents Platform</h1>
<p class="lead">Run AI agents over an API. Each one works in its own sandbox, every step
it takes lands in an event log you can stream, and spending is checked
before every model request.</p>
<div class="ctas"><a class="btn primary" href="{base}/quickstart/">Quickstart &rarr;</a>
<a class="btn" href="{base}/api/">API reference</a></div></div>

<p class="label">How the platform works</p>
<div class="facts">
<div><b>One event log</b><span>The transcript and the cost are computed from it, so they cannot drift from what happened.</span></div>
<div><b>Durable turns</b><span>A crashed worker's turn is resumed. A tool call is never retried behind the agent's back.</span></div>
<div><b>Disposable sandboxes</b><span>Files persist between turns. Machines come and go.</span></div>
</div>

<p class="label">Built on the platform</p>
<a class="feature" href="{base}/apps/"><span class="pill">App</span><b>Builder</b>
<span>Describe a web app in a chat and watch it get built, with a live preview, a real
database and every version kept. One agent definition on this API.</span>
<em>See how Builder works &rarr;</em></a>

<p class="label">Concepts</p>
<div class="cards">
{cards("Concepts")}
</div>

<p class="label">Reference</p>
<div class="cards">
{cards("Reference")}
<a class="card" href="{base}/{adrs[0]["slug"]}/"><b>Design decisions</b>
<span>{len(adrs)} short records of the choices that were hard to reverse, and why.</span></a>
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
        title="Overview", body=_index(pages, base), base=base, toc="",
        nav=_nav(pages, None, base)))
    return [p["slug"] for p in pages]


if __name__ == "__main__":
    target = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs_dist"
    slugs = build(target, sys.argv[2] if len(sys.argv) > 2 else "/docs")
    print(f"docs: {len(slugs)} pages -> {target}")
