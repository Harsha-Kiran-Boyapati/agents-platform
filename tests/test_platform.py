"""P1 conformance. Each test names an obligation from docs/VERIFICATION.md."""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.server import app                        # noqa: E402
from harness import loop                          # noqa: E402
from harness.client import Reply                  # noqa: E402
from projections.messages import to_messages      # noqa: E402
from projections.trace import to_trace            # noqa: E402
from projections.transcript import to_transcript  # noqa: E402
from runtime import sweeper, worker               # noqa: E402
from store import agents, db, events as log, sessions  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def agent():
    return agents.create(name="t", system="sys", tools=[])


def stub(*replies):
    """A model that returns canned replies, recording what it was sent."""
    seen = []

    def call(messages, defs, model=None, **kw):
        seen.append(messages)
        return replies[min(len(seen) - 1, len(replies) - 1)]
    call.seen = seen
    return call


def run(session_id, model_call):
    s = sessions.get(session_id)
    tid = sessions.primary_thread(session_id)["id"]
    for q in log.pending(session_id):
        log.mark_processed(q["id"], session_id, tid)
    return loop.step(agent=s["agent_snapshot"], events=log.read(session_id),
                     tools=worker._tools_for(s),
                     emit=lambda t, **p: log.append(session_id, t, thread_id=tid, **p),
                     model_call=model_call)


# ---- A1, A6: agents
def test_model_string_normalised_to_object(agent):
    assert agent["model"] == {"id": "meta/muse-spark-1.3-contributor"}
    assert agent["version"] == 1

def test_metadata_must_be_strings(client):
    r = client.post("/v1/agents", json={"name": "x", "metadata": {"n": 5}})
    assert r.status_code == 400


# ---- C1, C4: sessions
def test_session_starts_idle_with_no_events(agent):
    s = sessions.create(agent_id=agent["id"])
    assert s["status"] == "idle"
    assert log.read(s["id"]) == []

def test_initial_events_rejects_non_user_message(client, agent):
    r = client.post("/v1/sessions", json={"agent": agent["id"],
                                          "initial_events": [{"type": "user.interrupt"}]})
    assert r.status_code == 400

def test_overrides_resolve_into_snapshot_base_still_named(agent):
    s = sessions.create(agent_id=agent["id"], overrides={"system": None})
    assert s["agent_snapshot"]["system"] is None
    assert s["agent_snapshot"]["id"] == agent["id"]
    assert s["agent_overrides"] == {"system": None}


# ---- D1b: the null-processed_at rule
def test_to_messages_skips_unprocessed_events(agent):
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "never ran"}])
    msgs = to_messages(s["agent_snapshot"], log.read(s["id"]))
    assert all("never ran" not in str(m) for m in msgs)


# ---- §2: ordering
def test_processed_at_is_strictly_increasing(agent):
    s = sessions.create(agent_id=agent["id"])
    for i in range(5):
        log.append(s["id"], "agent.message", content=[{"type": "text", "text": str(i)}])
    ts = [e["processed_at"] for e in log.read(s["id"])]
    assert ts == sorted(ts) and len(set(ts)) == 5


# ---- §4: N uses -> N results -> ONE message
def test_parallel_tool_results_regroup_into_one_message(agent):
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "two"}])
    m = stub(Reply(tool_calls=[{"call_id": "c1", "name": "bash", "input": {"command": "echo A"}},
                               {"call_id": "c2", "name": "bash", "input": {"command": "echo B"}}],
                   stop_reason="tool_use"),
             Reply(text="done"))
    run(s["id"], m)
    evs = log.read(s["id"])
    assert sum(1 for e in evs if e["type"] == "agent.tool_use") == 2
    assert sum(1 for e in evs if e["type"] == "agent.tool_result") == 2
    msgs = to_messages(s["agent_snapshot"], evs)
    results = [m_ for m_ in msgs
               if m_["role"] == "user" and any(b["type"] == "tool_result" for b in m_["content"])]
    assert len(results) == 1 and len(results[0]["content"]) == 2   # one message, two blocks


def test_tool_result_pairs_by_tool_use_event_id(agent):
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])
    run(s["id"], stub(Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                         "input": {"command": "echo hi"}}],
                            stop_reason="tool_use"), Reply(text="ok")))
    evs = log.read(s["id"])
    use = next(e for e in evs if e["type"] == "agent.tool_use")
    res = next(e for e in evs if e["type"] == "agent.tool_result")
    assert res["payload"]["tool_use_id"] == use["id"]


# ---- resume: the whole point of events-as-state
def test_second_turn_replays_the_first(agent):
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "first"}])
    run(s["id"], stub(Reply(text="reply one")))
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "second"}])
    m = stub(Reply(text="reply two"))
    run(s["id"], m)
    sent = m.seen[0]
    flat = str(sent)
    assert "first" in flat and "reply one" in flat and "second" in flat
    assert sent[0]["role"] == "system"


# ---- F3 / recovery: a dangling tool_use is closed at-most-once
def test_sweeper_closes_dangling_tool_use(agent):
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "agent.tool_use", name="bash", input={"command": "x"}, call_id="c9")
    assert len(log.unanswered_tool_uses(s["id"])) == 1
    assert sweeper.close_dangling(s["id"]) == 1
    assert log.unanswered_tool_uses(s["id"]) == []
    res = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"][-1]
    assert res["payload"]["is_error"] is True
    msgs = to_messages(s["agent_snapshot"], log.read(s["id"]))  # request is valid again
    assert msgs[-1]["role"] == "user"


# ---- the lease
def test_lease_is_exclusive(agent):
    s = sessions.create(agent_id=agent["id"])
    assert sessions.claim(s["id"], "worker-a") is True
    assert sessions.claim(s["id"], "worker-b") is False
    sessions.release(s["id"])
    assert sessions.claim(s["id"], "worker-b") is True


# ---- projections
def test_transcript_groups_by_speaker_and_marks_queued(agent):
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "hi"}])
    run(s["id"], stub(Reply(text="hello")))
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "orphan"}])
    blocks = to_transcript(log.read(s["id"]))
    speakers = [b["speaker"] for b in blocks if b["kind"] == "block"]
    assert speakers == ["user", "agent"]
    assert any(b["kind"] == "queued" for b in blocks)


def test_trace_synthesises_tool_spans_and_reports_unclosed(agent):
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])
    run(s["id"], stub(Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                         "input": {"command": "echo t"}}],
                            stop_reason="tool_use"), Reply(text="ok")))
    t = to_trace(log.read(s["id"]))
    tools_ = [sp for sp in t["spans"] if sp["kind"] == "tool"]
    assert len(tools_) == 1 and tools_[0]["seconds"] is not None
    assert t["unclosed"] == 0
    log.append(s["id"], "span.model_request_start")
    assert to_trace(log.read(s["id"]))["unclosed"] == 1


# ---- HTTP
def test_http_round_trip(client, agent):
    r = client.post("/v1/sessions", json={"agent": agent["id"]})
    assert r.status_code == 201
    sid = r.json()["id"]
    assert client.get(f"/v1/sessions/{sid}").json()["status"] == "idle"
    assert client.get(f"/v1/sessions/{sid}/events").json()["data"] == []
    assert len(client.get(f"/v1/sessions/{sid}/threads").json()["data"]) == 1
    r = client.post(f"/v1/sessions/{sid}", json={"title": "renamed"})
    assert r.json()["title"] == "renamed"
    types = [e["type"] for e in client.get(f"/v1/sessions/{sid}/events").json()["data"]]
    assert "session.updated" in types


def test_http_event_wire_shape_is_flat(client, agent):
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "agent.message", content=[{"type": "text", "text": "hi"}])
    e = client.get(f"/v1/sessions/{s['id']}/events").json()["data"][0]
    assert set(e) == {"id", "type", "processed_at", "content"}   # no storage keys on the wire


def test_sweeper_recovers_an_abandoned_session(agent):
    """A worker claims, dies mid-tool, and its lease expires. The sweeper closes
    the dangling call, records the interruption, and hands the session back."""
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])
    assert sessions.claim(s["id"], "doomed-worker")
    log.append(s["id"], "agent.tool_use", name="bash", input={"command": "x"}, call_id="c1")
    db.q("UPDATE sessions SET lease_expires = now() - interval '1 minute' WHERE id = %s", s["id"])

    assert any(a["id"] == s["id"] for a in sessions.abandoned())
    repaired = [r for r in sweeper.sweep() if r["session_id"] == s["id"]]
    assert repaired and repaired[0]["closed_tool_calls"] == 1
    assert sessions.get(s["id"])["status"] == "idle"
    assert log.unanswered_tool_uses(s["id"]) == []
    types = [e["type"] for e in log.read(s["id"])]
    assert "session.status_rescheduled" in types
