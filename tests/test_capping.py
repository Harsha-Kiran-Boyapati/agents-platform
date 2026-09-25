"""Tool output is bounded before it is appended (docs/adr/0006).

The log is permanent, so this cannot be a projection concern: once an oversized
result is in, every reader pays for it forever.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from harness.activities import (CloseSandboxInput, RunToolInput, TurnInput,   # noqa: E402
                                close_sandbox, run_tool, start_sandbox)
from harness.tools import MAX_RESULT_BYTES, cap                       # noqa: E402
from store import agents, db, events as log, sessions                 # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def agent():
    a = agents.create(name="cap", system="sys", tools=[])
    yield a
    agents.purge(a["id"])


def _result_for(agent, command):
    """Drive the real activity, because the cap has to be at the append site."""
    s = sessions.create(agent_id=agent["id"])
    tid = sessions.primary_thread(s["id"])["id"]
    instance = start_sandbox(TurnInput(s["id"], tid))
    use = log.append(s["id"], "agent.tool_use", thread_id=tid,
                     name="bash", input={"command": command}, call_id="c1")
    run_tool(RunToolInput(s["id"], tid, use["id"], instance))
    # close it: an instance left running is a directory nobody will collect
    close_sandbox(CloseSandboxInput(s["id"], instance))
    return [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"][0]


# ---- the pure function
def test_a_short_result_is_untouched():
    assert cap("hello") == ("hello", None)


def test_the_head_and_the_tail_both_survive():
    kept, original = cap("START" + "x" * 200_000 + "END")
    assert kept.startswith("START") and kept.endswith("END")
    assert original == 200_008


def test_the_result_is_never_larger_than_the_limit():
    """The marker counts against the budget. Without that the cap overshoots by
    its own explanation."""
    kept, _ = cap("y" * 500_000)
    assert len(kept.encode("utf-8")) == MAX_RESULT_BYTES


def test_multibyte_characters_do_not_break_the_cut():
    """A byte slice can land inside a character, and a tool result must never
    fail to be recorded because of it."""
    kept, original = cap("é" * 100_000)
    assert isinstance(kept, str)
    assert len(kept.encode("utf-8")) <= MAX_RESULT_BYTES
    assert original == 200_000


# ---- at the append site
def test_a_huge_tool_result_is_truncated_before_the_append(agent):
    e = _result_for(agent, "python3 -c \"print('x'*1000000)\"")
    text = e["payload"]["content"][0]["text"]
    assert len(text.encode("utf-8")) <= MAX_RESULT_BYTES
    assert e["payload"]["truncated"] is True
    assert e["payload"]["original_bytes"] > 900_000
    assert "truncated" in text


def test_an_untruncated_result_carries_no_truncation_keys(agent):
    """Absent, not False. A reader checking `"truncated" in payload` must not be
    told every small result was considered."""
    e = _result_for(agent, "echo small")
    assert "small" in e["payload"]["content"][0]["text"]
    assert "truncated" not in e["payload"]
    assert "original_bytes" not in e["payload"]
