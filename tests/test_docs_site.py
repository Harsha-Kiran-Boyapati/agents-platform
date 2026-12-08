"""The public documentation site (deploy/build_docs.py).

It is published outside the token, so three things have to be true and are checked
here rather than hoped: no link on it is dead, nothing that is not meant to be
public is on it, and the app actually serves it without credentials.
"""
import importlib.util
import pathlib
import re
import sys

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from api import auth                                        # noqa: E402
from api.server import docs_routes                          # noqa: E402

_spec = importlib.util.spec_from_file_location("build_docs", ROOT / "deploy" / "build_docs.py")
build_docs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_docs)


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    out = tmp_path_factory.mktemp("site")
    slugs = build_docs.build(out, "/docs")
    return out, slugs


def _html(out, slug):
    return (out / slug / "index.html").read_text() if slug else (out / "index.html").read_text()


def _resolve(out, url):
    """A site URL, to the file that answers it."""
    path = url.split("#")[0].removeprefix("/docs").strip("/")
    f = out / path / "index.html" if path else out / "index.html"
    return f if f.exists() else None


def test_every_page_the_site_lists_is_built_and_every_adr_is_on_it(site):
    out, slugs = site
    assert (out / "index.html").exists()
    for slug in slugs:
        assert (out / slug / "index.html").exists(), slug
    adrs = {p.stem for p in (ROOT / "docs" / "adr").glob("*.md")}
    assert adrs == {s.removeprefix("adr/") for s in slugs if s.startswith("adr/")}


def test_no_link_on_the_site_is_dead(site):
    """Every link to another page lands on a page, and every `#fragment` lands on a
    heading that exists. A public site with dead links reads as abandoned."""
    out, slugs = site
    dead = []
    for slug in [""] + slugs:
        page = _html(out, slug)
        # a link within the page, such as the architecture reference's own contents
        for frag in re.findall(r'href="#([^"]+)"', page):
            if f'id="{frag}"' not in page:
                dead.append((slug or "index", f"#{frag}"))
        for href in re.findall(r'href="(/docs[^"]*)"', page):
            target = _resolve(out, href)
            if target is None:
                dead.append((slug or "index", href))
                continue
            if "#" in href:
                frag = href.split("#", 1)[1]
                if f'id="{frag}"' not in target.read_text():
                    dead.append((slug or "index", href))
    assert not dead, f"dead links: {dead[:8]}"


def test_a_links_to_a_document_that_is_not_published_becomes_text_not_a_dead_link(site):
    out, slugs = site
    for slug in slugs:
        h = _html(out, slug)
        assert ".md\"" not in h, f"{slug} still links to a markdown file"


def test_the_journals_are_not_published(site):
    """These are working notes, and some name the machine and its owner."""
    out, _ = site
    published = {p.parent.name for p in out.rglob("index.html")}
    for journal in ("reference", "sandbox-contracts", "filesystem", "temporal",
                    "runtime", "ui", "tasks", "sandbox", "cost"):
        assert journal not in published


def test_nothing_sensitive_is_on_the_site(site):
    out, _ = site
    text = "\n".join(f.read_text() for f in out.rglob("*.html"))
    for needle in (r"209\.38\.\d+\.\d+", r"@gmail\.com", r"hermes", r"/Users/hk",
                   r"plat_[A-Za-z0-9_-]{20,}", r"sk-or-", r"id_ed25519"):
        assert not re.search(needle, text), f"the site contains {needle}"


def test_the_site_asks_not_to_be_indexed(site):
    out, _ = site
    assert 'name="robots" content="noindex"' in _html(out, "architecture")


def test_how_it_works_renders_its_tables_and_diagrams(site):
    out, _ = site
    h = _html(out, "architecture")
    assert h.count("<table") >= 2
    assert "┌─ each step" in h, "the box-drawing diagram did not survive"
    assert 'id="the-system"' in h


def test_endpoints_show_their_method_and_adr_status_is_a_badge_not_raw_front_matter(site):
    out, slugs = site
    h = _html(out, "api")
    assert '<span class="verb post">POST</span><span class="path">/v1/agents</span>' in h
    assert '<span class="verb delete">DELETE</span>' in h
    for slug in slugs:
        assert "status: accepted" not in _html(out, slug), f"{slug}: front matter shows raw"
    assert 'class="status"' in _html(out, "adr/0015-a-sandbox-lifecycle-is-chosen-per-agent")


def test_titles_show_inline_code_rather_than_raw_backticks(site):
    out, slugs = site
    for slug in [""] + slugs:
        h = _html(out, slug)
        nav = h[h.index("<nav>"):h.index("</nav>")]
        assert "`" not in nav, f"{slug or 'index'}: a backtick shows in the nav"
        assert "`" not in re.search(r"<title>(.*?)</title>", h).group(1)
    assert "<code>processed_at</code>" in _html(out, "events")


def test_a_page_with_sections_gets_an_on_this_page_list_instead_of_a_run_on_contents(site):
    out, _ = site
    h = _html(out, "architecture")
    assert "On this page" in h and 'href="#the-system"' in h
    assert "<strong>Contents</strong>" not in h, "the hand-written contents list is still there"
    assert "Contents 1." not in re.sub(r"<[^>]+>", " ", h), "it rendered as one paragraph"
    assert "On this page" not in _html(out, ""), "the index has no sections to list"


def test_an_escaped_pipe_in_a_table_cell_shows_as_a_pipe(site):
    out, slugs = site
    for slug in slugs:
        assert "\\|" not in _html(out, slug), f"{slug}: a backslash-pipe shows on the page"


def test_every_page_has_a_way_to_the_next_one(site):
    out, slugs = site
    assert 'class="pager"' in _html(out, slugs[0])
    assert 'class="next"' not in _html(out, slugs[-1])
    assert 'class="prev"' in _html(out, slugs[-1])


def test_the_site_is_served_without_a_token_while_the_api_still_needs_one(site, monkeypatch):
    """BearerToken guards /v1 only. This is what makes the docs public, so it is
    asserted: a change that guarded everything would silently hide them."""
    out, _ = site
    monkeypatch.setenv(auth.ENV_VAR, "a-token")
    app = Starlette(routes=docs_routes(out), middleware=[Middleware(auth.BearerToken)])
    with TestClient(app) as c:
        assert c.get("/docs/").status_code == 200
        assert c.get("/docs/architecture/").status_code == 200
        assert "How the platform works" in c.get("/docs/").text
        assert c.get("/docs/architecture").history[0].status_code in (301, 307, 308)
        assert c.get("/docs/no-such-page/").status_code == 404
        assert c.get("/v1/me").status_code == 401


def test_a_checkout_that_never_built_the_docs_just_has_none(tmp_path):
    assert docs_routes(tmp_path / "missing") == []
