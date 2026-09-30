"""Both backends implement one contract: a handle names filesystem state, an
instance is a machine that lives for a turn.

The seam exists so swapping the host sandbox for a real one is a configuration
change. These tests make that claim checkable rather than asserted.
"""
import os
import pathlib
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sandbox                                             # noqa: E402
from sandbox import e2b, local                             # noqa: E402

LIVE = pytest.mark.live
NEEDS_KEY = pytest.mark.skipif(not os.environ.get("E2B_API_KEY"),
                               reason="needs E2B_API_KEY")


# ---- the contract, offline
@pytest.mark.parametrize("impl", [local, e2b], ids=["local", "e2b"])
def test_both_backends_satisfy_the_contract(impl):
    for name in sandbox.REQUIRED:
        assert callable(getattr(impl, name, None)), f"{impl.__name__} lacks {name}"


def test_the_backend_defaults_to_local(monkeypatch):
    """Not to whichever credential is in the environment: a machine with an E2B
    key in its shell must not silently start billing."""
    monkeypatch.delenv(sandbox.ENV_VAR, raising=False)
    monkeypatch.setenv("E2B_API_KEY", "looks-configured")
    assert sandbox.backend() is local


def test_the_backend_is_selected_explicitly(monkeypatch):
    monkeypatch.setenv(sandbox.ENV_VAR, "e2b")
    assert sandbox.backend() is e2b
    monkeypatch.setenv(sandbox.ENV_VAR, "local")
    assert sandbox.backend() is local


def test_an_unknown_backend_is_refused_loudly(monkeypatch):
    """Silently falling back would mean deploying with `PLATFORM_SANDBOX=E2B`
    typed wrong and running `shell=True` on the host anyway."""
    monkeypatch.setenv(sandbox.ENV_VAR, "docker")
    with pytest.raises(ValueError, match="expected 'local' or 'e2b'"):
        sandbox.backend()


def test_discarding_nothing_is_harmless():
    e2b.discard("")
    local.discard("")


# ---- the state/machine split, on the cheap backend
def test_a_handle_carries_the_filesystem_to_a_new_instance():
    """The whole design in four lines: work in one machine, keep the handle,
    and a *different* machine has the files."""
    a = local.start(None)
    local.execute(a, "echo turn-one > note.txt")
    handle = local.close(a)
    assert handle

    b = local.start(handle)
    assert b != a
    out, err = local.execute(b, "cat note.txt")
    assert not err and "turn-one" in out
    local.discard(local.close(b))
    local.discard(handle)


def test_starting_from_nothing_is_an_empty_box_not_an_error():
    """A session's first turn, and a session whose handle has gone, are the same
    case: the conversation is intact and only the files are missing."""
    i = local.start(None)
    out, err = local.execute(i, "ls -A")
    assert not err and out.strip() in ("", "(exit 0, no output)")
    local.discard(local.close(i))


def test_a_closed_instance_is_gone():
    i = local.start(None)
    local.discard(local.close(i))       # close hands back a handle; it owns it now
    out, err = local.execute(i, "echo anything")
    assert err and "not running" in out


def test_closing_an_unknown_instance_returns_no_handle():
    """So a caller keeps the handle it had rather than storing None over it."""
    assert local.close("never-existed") is None


def test_state_survives_a_chain_of_turns():
    handle = None
    for n in range(3):
        i = local.start(handle)
        local.execute(i, f"echo turn-{n} >> log.txt")
        prior, handle = handle, local.close(i)
        if prior:
            local.discard(prior)
    i = local.start(handle)
    out, _ = local.execute(i, "cat log.txt")
    assert out.split() == ["turn-0", "turn-1", "turn-2"]
    local.discard(local.close(i))
    local.discard(handle)


def test_a_symlink_cannot_carry_a_denied_file_into_the_next_turn(tmp_path, monkeypatch):
    """The copy between turns runs in the worker, outside `srt`. If it followed
    links, an agent could link to a file it is denied and read the contents one
    turn later -- a two-turn escape from the sandbox."""
    secret = pathlib.Path.home() / f".agents_platform_test_{os.getpid()}"
    secret.write_text("must-not-cross")
    try:
        a = local.start(None)
        local.execute(a, f"ln -s {secret} leak")
        handle = local.close(a)
        assert handle, "a symlink must not make close() fail"
        b = local.start(handle)
        out, _ = local.execute(b, "cat leak")
        assert "must-not-cross" not in out
        local.discard(local.close(b))
        local.discard(handle)
    finally:
        secret.unlink(missing_ok=True)


def test_a_dangling_symlink_does_not_lose_the_turn():
    a = local.start(None)
    local.execute(a, "echo kept > note.txt && ln -s /nonexistent dangling")
    handle = local.close(a)
    assert handle, "close() must survive a dangling link"
    b = local.start(handle)
    out, _ = local.execute(b, "cat note.txt")
    assert "kept" in out
    local.discard(local.close(b))
    local.discard(handle)


# ---- the same contract, against real E2B
@LIVE
@NEEDS_KEY
def test_e2b_carries_a_filesystem_between_instances():
    a = e2b.start(None)
    e2b.execute(a, "echo persisted > note.txt")
    handle = e2b.close(a)
    assert handle
    try:
        b = e2b.start(handle)
        assert b != a, "a new machine, not the old one resumed"
        out, err = e2b.execute(b, "cat note.txt")
        assert not err and "persisted" in out
        e2b.discard(e2b.close(b))
    finally:
        e2b.discard(handle)


@LIVE
@NEEDS_KEY
def test_e2b_starts_fresh_when_a_handle_has_gone():
    """A discarded handle must not fail a turn. The files are lost; the session
    is not."""
    a = e2b.start(None)
    handle = e2b.close(a)
    e2b.discard(handle)
    b = e2b.start(handle)
    try:
        out, err = e2b.execute(b, "echo still-works")
        assert not err and "still-works" in out
    finally:
        e2b.discard(e2b.close(b))


@LIVE
@NEEDS_KEY
def test_the_provider_key_is_not_in_the_sandbox():
    """The whole reason this backend exists. `local` can only scrub the
    environment; here the process is not even on our machine."""
    i = e2b.start(None)
    try:
        out, _ = e2b.execute(i, "printenv")
        assert "OPENROUTER_API_KEY" not in out
        assert "E2B_API_KEY" not in out
    finally:
        e2b.discard(e2b.close(i))


@LIVE
@NEEDS_KEY
def test_a_dead_instance_reports_a_tool_error_not_a_crash():
    i = e2b.start(None)
    e2b.discard(e2b.close(i))
    out, err = e2b.execute(i, "echo anything")
    assert err and "sandbox error" in out
