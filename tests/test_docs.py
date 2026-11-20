"""The architecture reference must not name things that are gone.

docs/ARCHITECTURE.md is held to the same rule as API.md: true at every commit. A
reference that has rotted is worse than none, because it is believed. This cannot
check that a sentence is *right*, but it catches the common rot -- a file renamed, a
function deleted, an environment variable dropped -- which is most of it.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "ARCHITECTURE.md").read_text()
CODE = "\n".join(p.read_text() for ext in ("py", "yml", "sql", "sh")
                 for p in ROOT.rglob(f"*.{ext}")
                 if not any(part in (".venv", "node_modules", "ui") for part in p.parts)
                 and "tests" not in p.parts)

# `path/to/file.ext` or `path/to/file.py::Symbol.method` in backticks
PATH = re.compile(r"`((?:[a-z_]+/)+[A-Za-z0-9_.-]+\.(?:py|sql|md|sh|yml))(?:::([A-Za-z_][A-Za-z0-9_.]*))?`")


def test_every_file_the_reference_names_exists():
    missing = sorted({m.group(1) for m in PATH.finditer(DOC)
                      if not (ROOT / m.group(1)).exists()})
    assert not missing, f"ARCHITECTURE.md names files that are gone: {missing}"


def test_every_symbol_the_reference_names_exists_in_its_file():
    gone = []
    for m in PATH.finditer(DOC):
        path, symbol = m.group(1), m.group(2)
        if symbol and (ROOT / path).exists():
            if symbol.split(".")[0] not in (ROOT / path).read_text():
                gone.append(f"{path}::{symbol}")
    assert not gone, f"ARCHITECTURE.md names symbols that are gone: {gone}"


def test_every_setting_in_the_configuration_table_is_read_somewhere():
    table = DOC.split("### Configuration", 1)[1].split("\n---\n", 1)[0]
    names = set(re.findall(r"`([A-Z][A-Z0-9_]{3,})`", table))
    assert len(names) >= 12, "the configuration table was not parsed"
    unread = sorted(n for n in names if n not in CODE)
    assert not unread, f"documented settings nothing reads: {unread}"


def test_the_table_of_contents_points_at_real_headings():
    def anchor(h):
        return re.sub(r"[^a-z0-9 -]", "", h.lower()).strip().replace(" ", "-")
    headings = {anchor(h) for h in re.findall(r"^## (.+)$", DOC, re.M)}
    links = re.findall(r"\]\(#([^)]+)\)", DOC)
    assert len(links) >= 15
    broken = [l for l in links if l not in headings]
    assert not broken, f"contents entries with no heading: {broken}"
