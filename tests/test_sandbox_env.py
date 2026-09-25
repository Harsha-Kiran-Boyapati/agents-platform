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


# ---- real isolation, when Anthropic's sandbox runtime is installed
SRT = pytest.mark.skipif(local._srt() is None,
                         reason="needs `srt` (npm i -g @anthropic-ai/sandbox-runtime)")


@SRT
def test_a_secret_cannot_be_read_by_absolute_path(box):
    """The hole the environment scrub could not close, and the reason `srt` is
    worth a dependency: scrubbing `env` hides the variable, it does not stop
    `cat ~/.bashrc` reading the same key out of a shell profile."""
    out, err = local.execute(box, f"cat {os.path.expanduser('~')}/.bashrc")
    assert err and "not permitted" in out.lower()


@SRT
def test_writes_outside_the_instance_are_refused(box):
    out, err = local.execute(box, f"echo escaped > {os.path.expanduser('~')}/escaped.txt")
    assert err and "not permitted" in out.lower()
    assert not os.path.exists(os.path.expanduser("~/escaped.txt"))


@SRT
def test_the_network_is_closed_by_default(box):
    """`srt` refuses a `*` allowlist outright, so there is no unrestricted mode
    to fall back to. Empty is the honest default; hosts are listed in
    PLATFORM_SANDBOX_HOSTS, which is the reference's `limited` networking."""
    out, err = local.execute(box, "curl -s -m 8 -o /dev/null -w '%{http_code}' https://example.com")
    assert err or out.strip() in ("000", "")


@SRT
def test_the_instance_starts_empty_and_stays_the_agents_own(box):
    """srt opens a mux socket in TMPDIR. Pointed at the instance, it would sit in
    the agent's working directory and be snapshotted into the session's state."""
    assert local.execute(box, "ls -A")[0] in ("", "(exit 0, no output)")
    local.execute(box, "echo mine > f.txt")
    assert local.execute(box, "ls -A")[0].split() == ["f.txt"]


@SRT
def test_ordinary_work_still_works(box):
    """A sandbox that breaks the tools is not a safer sandbox."""
    out, err = local.execute(box, "python3 -c 'print(6*7)' && echo done")
    assert not err and "42" in out and "done" in out
