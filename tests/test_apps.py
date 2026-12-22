"""Home screen cards for apps that run as their own services (api/apps.py)."""
import json

from api import apps


def test_the_repo_lists_the_coach_and_log_it():
    slugs = [a["slug"] for a in apps.listed()]
    assert {"coach", "logit"} <= set(slugs)
    for a in apps.listed():
        assert a["id"] == f"app:{a['slug']}" and a["path"].startswith("/") and a["product"]


def test_an_agent_product_with_the_same_slug_wins(tmp_path):
    f = tmp_path / "apps.json"
    f.write_text(json.dumps([{"slug": "coach", "product": "Coach", "path": "/coach/"},
                             {"slug": "logit", "product": "Log It", "path": "/log/", "blurb": "b"}]))
    agent = [{"id": "agent_1", "product": "Career Coach", "slug": "coach", "path": "/coach/", "blurb": "x"}]
    out = apps.merge(agent, apps.listed(f))
    assert [p["id"] for p in out] == ["agent_1", "app:logit"]


def test_a_missing_or_broken_file_is_no_cards(tmp_path):
    assert apps.listed(tmp_path / "nope.json") == []
    (tmp_path / "bad.json").write_text("{not json")
    assert apps.listed(tmp_path / "bad.json") == []
    (tmp_path / "half.json").write_text(json.dumps([{"slug": "x"}, "junk", {"slug": "y", "product": "Y", "path": "/y/"}]))
    assert [a["slug"] for a in apps.listed(tmp_path / "half.json")] == ["y"]
