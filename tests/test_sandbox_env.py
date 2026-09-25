"""What a tool command may see of our environment.

Mitigation, not isolation: the process still runs on the host, so a determined
command can read a secret by absolute path. These tests pin the part that IS
fixable -- that the provider key is not simply handed over.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sandbox import local                                  # noqa: E402


@pytest.fixture
def box():
    instance = local.start(None)
    yield instance
    local.discard(local.close(instance))


def test_a_tool_cannot_read_the_provider_key(box, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret-value-do-not-leak")
    out, err = local.execute(box, "printenv")
    assert not err
    assert "OPENROUTER_API_KEY" not in out
    assert "sk-or-v1-secret-value-do-not-leak" not in out


def test_other_secrets_are_not_inherited_either(box, monkeypatch):
    """An allowlist, so a variable added later is excluded by default rather
    than needing to be remembered."""
    monkeypatch.setenv("SOME_FUTURE_TOKEN", "whatever")
    out, _ = local.execute(box, "printenv")
    assert "SOME_FUTURE_TOKEN" not in out


def test_home_does_not_point_at_the_real_home(box):
    """The real HOME holds a shell profile with provider keys in it, so `cat
    ~/.bashrc` would defeat the scrub entirely."""
    out, _ = local.execute(box, "echo $HOME")
    assert os.path.expanduser("~") not in out
    assert box in out      # the instance's own directory


def test_a_command_needing_path_still_works(box):
    """Scrubbing is worthless if it breaks the tool. `ls` has to resolve."""
    out, err = local.execute(box, "ls -a && echo PATH_OK")
    assert not err and "PATH_OK" in out
