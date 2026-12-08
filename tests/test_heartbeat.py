"""A blocking activity keeps heartbeating (harness/heartbeat.py).

`call_model` and `run_tool` carry `heartbeat_timeout=30s`, and Temporal only counts a
heartbeat the activity sends. Nothing sent one, so any model request or command that ran
past thirty seconds was declared dead -- found when a month of categorised transactions
took a model longer than that to write. These tests drive the real activities slowly,
because the bug lived at the call sites, not in a helper.
"""
import os
import sys
import time

import pytest
from temporalio.testing import ActivityEnvironment

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from harness import activities as act, heartbeat                      # noqa: E402
from harness.client import Reply                                       # noqa: E402
from harness.activities import CallModelInput, RunToolInput, TurnInput   # noqa: E402
from harness.tools import ToolResult                                   # noqa: E402
from store import agents, db, events as log, sessions                  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(heartbeat, "EVERY", 0.02)


@pytest.fixture
def session():
    a = agents.create(name="hb", system="sys", tools=[])
    s = sessions.create(agent_id=a["id"])
    yield s, sessions.primary_thread(s["id"])["id"]
    agents.purge(a["id"])


def run(fn, *args):
    """Run an activity the way a worker does, and return (result, heartbeats seen)."""
    beats = []
    env = ActivityEnvironment()
    env.on_heartbeat = lambda *d: beats.append(d)
    return env.run(fn, *args), beats


def test_the_block_heartbeats_while_it_runs_and_stops_when_it_ends(fast):
    def slow():
        with heartbeat.heartbeating():
            time.sleep(0.25)
    _, beats = run(slow)
    assert len(beats) >= 3, "a block longer than the interval must heartbeat repeatedly"

    seen = len(beats)
    time.sleep(0.1)
    assert len(beats) == seen, "the thread must not outlive the block"


def test_outside_an_activity_it_does_nothing_and_does_not_fail():
    with heartbeat.heartbeating(every=0.01):
        time.sleep(0.05)


def test_a_slow_model_request_keeps_its_activity_alive(fast, session, monkeypatch):
    s, tid = session
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "hi"}])

    def slow_model(*a, **k):
        time.sleep(0.25)
        return Reply(text="ok")
    monkeypatch.setattr(act.client, "call", slow_model)

    _, beats = run(act.call_model, CallModelInput(s["id"], tid, "hb-1"))
    assert len(beats) >= 3, "call_model blocked silently: Temporal would have killed it at 30s"


def test_a_slow_tool_keeps_its_activity_alive(fast, session, monkeypatch):
    s, tid = session
    use = log.append(s["id"], "agent.tool_use", thread_id=tid, name="bash",
                     input={"command": "sleep"}, call_id="c1")

    class SlowRegistry:
        def run(self, name, args):
            time.sleep(0.25)
            return ToolResult("done", False)
    monkeypatch.setattr(act, "registry_for", lambda instance, agent=None: SlowRegistry())

    _, beats = run(act.run_tool, RunToolInput(s["id"], tid, use["id"], "inst"))
    assert len(beats) >= 3, "run_tool blocked silently: Temporal would have killed it at 30s"
