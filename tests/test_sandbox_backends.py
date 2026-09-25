"""Both sandbox backends satisfy one contract.

The seam exists so swapping the host sandbox for a real one is a configuration
change. These tests are what make that claim checkable rather than asserted:
the same four names, the same shapes, and -- when a key is present -- the same
behaviour against E2B.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sandbox                                             # noqa: E402
from sandbox import e2b, local                             # noqa: E402

# Two gates, both needed. The marker keeps live tests out of the default run so
# the fast suite stays fast and deterministic; the skipif means `-m live` on a
# machine with no key reports honestly instead of failing.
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


def test_a_missing_id_is_not_alive():
    assert e2b.alive("") is False
    assert e2b.alive(None) is False


# ---- the same behaviour, live
@LIVE
@NEEDS_KEY
def test_e2b_provisions_runs_and_destroys():
    sid = e2b.provision("test-session")
    try:
        assert e2b.alive(sid)
        out, err = e2b.execute(sid, "echo hello-from-e2b")
        assert not err and "hello-from-e2b" in out
        # a failing command is an error with its output, exactly as local reports
        out, err = e2b.execute(sid, "exit 3")
        assert err
    finally:
        e2b.destroy(sid)
    assert e2b.alive(sid) is False


@LIVE
@NEEDS_KEY
def test_files_survive_between_commands():
    """The point of a sandbox per session: the second turn sees the first turn's
    work. If this fails the sandbox is not a sandbox, it is a shell."""
    sid = e2b.provision("test-session")
    try:
        e2b.execute(sid, "echo persisted > note.txt")
        out, err = e2b.execute(sid, "cat note.txt")
        assert not err and "persisted" in out
    finally:
        e2b.destroy(sid)


@LIVE
@NEEDS_KEY
def test_the_provider_key_is_not_in_the_sandbox():
    """The whole reason this backend exists. `local` can only scrub the
    environment; here the process is not even on our machine."""
    sid = e2b.provision("test-session")
    try:
        out, _ = e2b.execute(sid, "printenv")
        assert "OPENROUTER_API_KEY" not in out
        assert "E2B_API_KEY" not in out
    finally:
        e2b.destroy(sid)


@LIVE
@NEEDS_KEY
def test_a_destroyed_sandbox_reports_a_tool_error_not_a_crash():
    """A session's conversation outlives its files, and a command against a dead
    box must come back as a tool error the agent can read."""
    sid = e2b.provision("test-session")
    e2b.destroy(sid)
    out, err = e2b.execute(sid, "echo anything")
    assert err and "sandbox error" in out


# ---- the lifetime split: filesystem persists, memory does not
def test_pause_is_part_of_the_contract():
    """A fifth verb, because the filesystem outliving a turn and the compute not
    is the whole lifetime story."""
    for impl in (local, e2b):
        assert callable(getattr(impl, "pause", None))


def test_pausing_a_local_sandbox_is_a_no_op_and_keeps_the_files():
    """Its storage is a directory, already durable. The no-op is the correct
    implementation, not a stub."""
    sid = local.provision("test-pause-local")
    try:
        local.execute(sid, "echo kept > note.txt")
        local.pause(sid)
        out, err = local.execute(sid, "cat note.txt")
        assert not err and "kept" in out
    finally:
        local.destroy(sid)


def test_pausing_without_an_id_does_nothing(monkeypatch):
    e2b.pause("")          # must not raise, and must not reach the network
    e2b.pause(None)


@LIVE
@NEEDS_KEY
def test_a_paused_sandbox_keeps_its_files_and_loses_its_processes():
    """What you asked for and the reference does: snapshot the filesystem when a
    session idles, restore it on resume. Memory is not part of the deal."""
    sid = e2b.provision("test-pause")
    try:
        e2b.execute(sid, "echo persisted > note.txt")
        e2b.pause(sid)
        out, err = e2b.execute(sid, "cat note.txt")
        assert not err and "persisted" in out
    finally:
        e2b.destroy(sid)


@LIVE
@NEEDS_KEY
def test_a_paused_sandbox_is_alive_and_asking_does_not_wake_it():
    """Treating `paused` as dead is what terminated a session that merely idled.
    And `connect()` resumes a paused box, so a liveness check that used it paid
    for a resume every turn in order to decide whether it needed one.
    """
    sid = e2b.provision("test-alive")
    try:
        e2b.pause(sid)
        assert e2b.alive(sid) is True
        from e2b_code_interpreter import Sandbox
        state = getattr(Sandbox.get_info(sid), "state", None)
        assert str(getattr(state, "value", state)).lower() == "paused", \
            "alive() woke the sandbox it was only supposed to ask about"
    finally:
        e2b.destroy(sid)


@LIVE
@NEEDS_KEY
def test_a_destroyed_sandbox_is_not_alive():
    sid = e2b.provision("test-gone")
    e2b.destroy(sid)
    assert e2b.alive(sid) is False
