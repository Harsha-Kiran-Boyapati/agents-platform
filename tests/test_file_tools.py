"""write_file and edit_file, on the local backend.

They are built on `execute` alone, so passing here and the E2B run of the
same commands (base64, printf, mkdir) is the whole contract.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sandbox import local                                    # noqa: E402
from tools import registry_for                               # noqa: E402
from tools.files import EditFile, WriteFile                  # noqa: E402


@pytest.fixture
def box():
    inst = local.start(None)
    yield inst
    local.kill(inst)


AWKWARD = "line 'one'\nEOF\n$HOME `x` \\n \"q\"\n  indented\n"


def test_write_file_keeps_every_byte_and_makes_directories(box):
    r = WriteFile(box).run("app/src/App.jsx", AWKWARD)
    assert not r.is_error
    assert (local.LIVE / box / "app/src/App.jsx").read_text() == AWKWARD


def test_edit_file_replaces_exactly_one_match(box):
    WriteFile(box).run("a.txt", AWKWARD)
    r = EditFile(box).run("a.txt", "  indented", "  changed")
    assert not r.is_error
    assert (local.LIVE / box / "a.txt").read_text() == AWKWARD.replace("  indented", "  changed")


@pytest.mark.parametrize("old, needle", [("nowhere", "not found"), ("e", "times")])
def test_edit_file_refuses_a_missing_or_ambiguous_match(box, old, needle):
    WriteFile(box).run("a.txt", AWKWARD)
    r = EditFile(box).run("a.txt", old, "x")
    assert r.is_error and needle in r.text
    assert (local.LIVE / box / "a.txt").read_text() == AWKWARD     # untouched


def test_edit_file_on_a_missing_file_is_an_error(box):
    r = EditFile(box).run("nope.txt", "a", "b")
    assert r.is_error and "could not read" in r.text


@pytest.mark.parametrize("path", ["/etc/passwd", "../x", "a/../../x", ""])
def test_paths_cannot_leave_the_working_directory(box, path):
    assert WriteFile(box).run(path, "x").is_error
    assert EditFile(box).run(path, "a", "b").is_error


def test_file_tools_are_opt_in_by_name():
    names = lambda agent: [d["name"] for d in registry_for("", agent).definitions()]
    assert names({"tools": []}) == ["bash"]
    assert names({"tools": ["write_file", "edit_file"]}) == ["bash", "write_file", "edit_file"]
    assert names({"tools": [{"name": "edit_file"}]}) == ["bash", "edit_file"]
