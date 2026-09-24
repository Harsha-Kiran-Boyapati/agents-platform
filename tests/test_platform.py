"""P1 conformance. Each test names an obligation from docs/VERIFICATION.md."""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.server import app                        # noqa: E402
from harness.client import Reply                  # noqa: E402
from projections.messages import to_messages      # noqa: E402
from projections.trace import to_trace            # noqa: E402
from projections.transcript import to_transcript  # noqa: E402
from harness import client as client_mod          # noqa: E402
from harness import sweeper, worker               # noqa: E402
from tools import registry_for                    # noqa: E402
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
    a = agents.create(name="t", system="sys", tools=[])
    yield a
    # the log is the state; a test's leftovers are not part of it. Without this
    # a run left ~25 agents behind, and they accumulated into the thousands.
    agents.purge(a["id"])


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
    return worker._advance(
        agent=s["agent_snapshot"], events=log.read(session_id),
        tools=registry_for(s),
        emit=lambda t, **p: log.append(session_id, t, thread_id=tid, **p),
        model_call=model_call, interrupted=lambda: False, affordable=lambda: True)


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


# ---- failure paths (docs/RUNTIME.md)
def test_transient_model_error_retries_and_logs_rescheduled(agent):
    """A retryable failure is visible in the log as rescheduled, not hidden."""
    from harness.client import ModelUnavailable
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])
    calls = {"n": 0}

    def flaky(messages, defs, model=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ModelUnavailable("model 429: slow down", status=429)
        return Reply(text="recovered")

    worker.BACKOFF = 1.0          # keep the test fast
    assert run(s["id"], flaky) == "end_turn"
    types = [e["type"] for e in log.read(s["id"])]
    assert "session.status_rescheduled" in types
    assert "session.error" not in types
    assert calls["n"] == 2


def test_exhausted_retries_end_the_session(agent):
    from harness.client import ModelUnavailable
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])

    def always_429(messages, defs, model=None, **kw):
        raise ModelUnavailable("model 429", status=429)

    worker.BACKOFF = 1.0
    assert run(s["id"], always_429) == "error"
    err = [e for e in log.read(s["id"]) if e["type"] == "session.error"][-1]
    assert err["payload"]["error"]["retry_status"]["type"] == "exhausted"


def test_non_retryable_model_error_is_terminal(agent):
    from harness.client import ModelRejected
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])

    def bad_request(messages, defs, model=None, **kw):
        raise ModelRejected("model 400: bad tool schema", status=400)

    assert run(s["id"], bad_request) == "error"
    err = [e for e in log.read(s["id"]) if e["type"] == "session.error"][-1]
    assert err["payload"]["error"]["retry_status"]["type"] == "terminal"


def test_vanished_sandbox_terminates_rather_than_starting_an_empty_one(agent):
    """The conversation survives, the files do not. Saying so beats silently
    running on an empty box under a history that assumes otherwise."""
    from sandbox import local
    s = sessions.create(agent_id=agent["id"])
    local.destroy(s["sandbox_id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])
    assert worker.run_turn(s["id"]) == "error"
    err = [e for e in log.read(s["id"]) if e["type"] == "session.error"][-1]
    assert err["payload"]["error"]["type"] == "sandbox_unavailable"
    assert sessions.get(s["id"])["status"] == "terminated"


def test_heartbeat_holds_the_lease_through_a_slow_tool(agent):
    """The bug this closes: emit() fires before a tool and after it, so a tool
    outliving the lease let the sweeper reclaim the session mid-flight."""
    import time
    from harness.worker import _Heartbeat
    s = sessions.create(agent_id=agent["id"])
    assert sessions.claim(s["id"], "slow-worker")
    db.q("UPDATE sessions SET lease_expires = now() + interval '1 second' WHERE id = %s",
         s["id"])
    with _Heartbeat(s["id"], "slow-worker", 0.3):
        time.sleep(1.6)                                   # outlives the original lease
        assert not any(a["id"] == s["id"] for a in sessions.abandoned())
    assert sessions.claim(s["id"], "thief") is False      # still held


def test_interrupt_ends_the_turn_with_end_turn_then_drains_the_follow_up(agent, monkeypatch):
    """Interrupt-then-redirect in one call, as the reference does it: the
    interrupted period ends with end_turn -- no interrupt-specific reason -- and
    the queued follow-up starts the next period."""
    monkeypatch.setattr("harness.step.client.call",
                        lambda m, d, model=None, **k: Reply(text="ok"))
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "long job"}])
    log.queue(s["id"], "user.interrupt")
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "instead do this"}])

    assert worker.start_turn(s["id"])
    # stubbed: this asserts interrupt semantics, not the model's mood. Driving a
    # real model here made the run flaky -- a turn that hit MAX_STEPS ended with
    # max_steps_reached and failed the end_turn assertion.
    worker.drive_and_drain(s["id"], model_call=stub(Reply(text="ok")))

    evs = log.read(s["id"])
    types = [e["type"] for e in evs]
    assert "user.interrupt" in types
    idles = [e for e in evs if e["type"] == "session.status_idle"]
    assert idles and all(i["payload"]["stop_reason"]["type"] == "end_turn" for i in idles)
    assert log.pending(s["id"]) == []                     # the follow-up was drained
    assert types.count("session.status_running") >= 2     # a second period ran


def test_ui_read_side_contracts(client, agent):
    """The three things the UI needs beyond the plain event wire."""
    s = sessions.create(agent_id=agent["id"], title="ui")
    log.append(s["id"], "session.usage", usage={"input_tokens": 5, "output_tokens": 2})
    row = next(r for r in client.get("/v1/sessions").json()["data"] if r["id"] == s["id"])
    assert row["agent_name"] == agent["name"]                       # no N+1 for a column
    assert client.get("/v1/sessions?status=idle").json()["data"]     # status filter
    e = client.get(f"/v1/sessions/{s['id']}/events?preview=1").json()["data"][0]
    assert e["preview"] == "5 in / 2 out cumulative"                 # beats raw-JSON fallback


# ---- compaction (docs/HARNESS.md, docs/RUNTIME.md §3)
def _long_history(sid, n=10):
    for i in range(n):
        log.append(sid, "user.message", content=[{"type": "text", "text": f"ask {i}"}])
        log.append(sid, "agent.message", content=[{"type": "text", "text": f"answer {i}"}])


def test_compaction_trigger_reads_tokens_from_the_log_not_a_tokenizer(agent):
    """The last span carries exactly what the provider counted, so the trigger
    reads a fact instead of estimating."""
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    a = dict(agent, model={"id": "m", "context_window": 1000})
    assert compact.should_compact(a, log.read(s["id"])) is False
    log.append(s["id"], "span.model_request_end",
               model_usage={"input_tokens": 900, "output_tokens": 5})
    assert compact.last_request_tokens(log.read(s["id"])) == 900
    assert compact.should_compact(a, log.read(s["id"])) is True


def test_compaction_appends_and_the_projection_narrows(agent):
    """The log is immutable: compaction adds an event, and only to_messages
    shrinks. The dropped turns stay queryable."""
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    _long_history(s["id"], 10)
    before = log.read(s["id"])
    long_msgs = to_messages(agent, before)

    mark = compact.compact(agent=dict(agent, model={"id": "m"}), events=before,
                           emit=lambda t, **p: log.append(s["id"], t, **p),
                           model_call=lambda m, d, model=None, **k: Reply(text="SUMMARY"))
    assert mark is not None

    after = log.read(s["id"])
    assert len(after) > len(before)                   # history grew, not shrank
    short = to_messages(agent, after)
    assert len(short) < len(long_msgs)                # the projection narrowed
    assert "SUMMARY" in str(short)
    assert "[original request] ask 0" in str(short)   # first ask pinned verbatim
    assert "answer 3" not in str(short)               # mid-history folded away
    assert "ask 9" in str(short)                      # tail kept verbatim
    assert any(e["type"] == "agent.thread_context_compacted" for e in after)
    assert "ask 0" in str(after)                      # still in the table


def test_overflow_error_compacts_and_retries_instead_of_dying(agent, monkeypatch):
    """A context overflow is a 400 -- not retryable as-is, but fixable."""
    from harness.client import ContextOverflow
    s = sessions.create(agent_id=agent["id"])
    _long_history(s["id"], 8)
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    calls = {"n": 0}

    def overflowing(messages, defs, model=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ContextOverflow("model 400: prompt is too long for this model", status=400)
        return Reply(text="fits now")

    assert run(s["id"], overflowing) == "end_turn"
    types = [e["type"] for e in log.read(s["id"])]
    assert "agent.thread_context_compacted" in types
    assert "session.error" not in types
    assert calls["n"] >= 2


def test_the_taxonomy_maps_each_failure_to_one_action():
    """Four classes, because there are four things the runtime can do about a
    failure. A fifth would have to earn a fifth action."""
    from harness import client
    assert isinstance(client.classify(400, "prompt is too long"), client.ContextOverflow)
    assert isinstance(client.classify(400, "bad tool schema"), client.ModelRejected)
    assert isinstance(client.classify(429, "slow down"), client.ModelUnavailable)
    # our account, not the user's request -- must never read as a rejection
    assert isinstance(client.classify(402, "insufficient credits"), client.ProviderError)
    # "no provider meets your routing requirements" is a constraint, not a blip
    assert isinstance(client.classify(503, "no provider"), client.ProviderError)
    # a timeout may already have been billed in full, so it is not a free retry
    assert client.classify(None, "timed out").maybe_charged is True


def test_compaction_never_orphans_a_tool_result(agent):
    """Cutting between a tool_use and its result leaves the tail beginning with
    an unanswered result, which both wire formats reject."""
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    for i in range(6):
        log.append(s["id"], "user.message", content=[{"type": "text", "text": f"q{i}"}])
        use = log.append(s["id"], "agent.tool_use", name="bash",
                         input={"command": f"echo {i}"}, call_id=f"c{i}")
        log.append(s["id"], "agent.tool_result", tool_use_id=use["id"], call_id=f"c{i}",
                   is_error=False, content=[{"type": "text", "text": str(i)}])
    mark = compact.compact(agent=dict(agent, model={"id": "m"}), events=log.read(s["id"]),
                           emit=lambda t, **p: log.append(s["id"], t, **p),
                           model_call=lambda m, d, model=None, **k: Reply(text="S"))
    assert mark is not None
    msgs = to_messages(agent, log.read(s["id"]))
    # every tool_result in the projection has its tool_use in an earlier message
    uses, results = set(), []
    for m in msgs:
        if not isinstance(m["content"], list):
            continue
        for b in m["content"]:
            if b["type"] == "tool_use":
                uses.add(b["call_id"])
            elif b["type"] == "tool_result":
                results.append(b["call_id"])
    assert results and all(r in uses for r in results), "orphaned tool_result"


def test_compaction_pins_the_original_request(agent):
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "user.message",
               content=[{"type": "text", "text": "build me a parser for RFC 5322"}])
    _long_history(s["id"], 9)
    compact.compact(agent=dict(agent, model={"id": "m"}), events=log.read(s["id"]),
                    emit=lambda t, **p: log.append(s["id"], t, **p),
                    model_call=lambda m, d, model=None, **k: Reply(text="drifted summary"))
    flat = str(to_messages(agent, log.read(s["id"])))
    assert "RFC 5322" in flat          # survives the fold verbatim
    assert "drifted summary" in flat


# ---- tiered context reduction: clear tool results before paying for a summary
def _tool_history(sid, n=6, size=400):
    for i in range(n):
        log.append(sid, "user.message", content=[{"type": "text", "text": f"q{i}"}])
        use = log.append(sid, "agent.tool_use", name="bash",
                         input={"command": f"cat big{i}"}, call_id=f"c{i}")
        log.append(sid, "agent.tool_result", tool_use_id=use["id"], call_id=f"c{i}",
                   is_error=False, content=[{"type": "text", "text": "X" * size}])


def test_clearing_old_tool_results_is_tier_one_and_costs_no_model_call(agent):
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    _tool_history(s["id"], 6)
    calls = {"n": 0}

    def never(messages, defs, model=None, **kw):
        calls["n"] += 1
        return Reply(text="should not be needed")

    evs = log.read(s["id"])
    tier = compact.reduce(agent=dict(agent, model={"id": "m"}), events=evs,
                          emit=lambda t, **p: log.append(s["id"], t, **p),
                          model_call=never)
    assert tier == "cleared_tool_results"
    assert calls["n"] == 0                      # free: no summarisation
    flat = str(to_messages(agent, log.read(s["id"])))
    assert "cleared to reclaim context" in flat
    assert flat.count("X" * 400) == 3           # the newest KEEP_RESULTS survive whole


def test_clearing_preserves_structure_and_the_original_output_stays_in_the_log(agent):
    """The result event is never rewritten -- a marker event is appended and the
    projection substitutes. Same bargain compaction makes."""
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    _tool_history(s["id"], 6)
    compact.reduce(agent=dict(agent, model={"id": "m"}), events=log.read(s["id"]),
                   emit=lambda t, **p: log.append(s["id"], t, **p))
    after = log.read(s["id"])
    assert any("X" * 400 in str(e["payload"]) for e in after)    # still in the table

    msgs = to_messages(agent, after)
    uses, results = set(), []
    for m in msgs:
        if isinstance(m["content"], list):
            for b in m["content"]:
                if b["type"] == "tool_use":
                    uses.add(b["call_id"])
                elif b["type"] == "tool_result":
                    results.append(b["call_id"])
    assert len(results) == 6 and all(r in uses for r in results)   # pairing intact


def test_summarisation_is_tier_two_once_there_is_nothing_left_to_clear(agent):
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    _long_history(s["id"], 10)          # messages only, no tool results
    calls = {"n": 0}

    def summariser(messages, defs, model=None, **kw):
        calls["n"] += 1
        return Reply(text="SUMMARY")

    tier = compact.reduce(agent=dict(agent, model={"id": "m"}), events=log.read(s["id"]),
                          emit=lambda t, **p: log.append(s["id"], t, **p),
                          model_call=summariser)
    assert tier == "summarised" and calls["n"] == 1


def test_compacting_twice_folds_against_the_already_folded_head(agent):
    """The projection oscillates; the log only grows. And a second summary is
    built from the first summary plus what followed -- not from the raw history
    again, which would re-pay for tokens already paid for."""
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    emit = lambda t, **p: log.append(s["id"], t, **p)      # noqa: E731
    A = dict(agent, model={"id": "m"})

    _long_history(s["id"], 8)
    compact.compact(agent=A, events=log.read(s["id"]), emit=emit,
                    model_call=lambda m, d, model=None, **k: Reply(text="SUMMARY-1"))
    after_one = len(to_messages(agent, log.read(s["id"])))

    _long_history(s["id"], 8)
    seen = {}

    def summariser(msgs, d, model=None, **k):
        seen["head"] = str(msgs)
        return Reply(text="SUMMARY-2")

    rows_before = len(log.read(s["id"]))
    compact.compact(agent=A, events=log.read(s["id"]), emit=emit, model_call=summariser)
    msgs = to_messages(agent, log.read(s["id"]))

    assert "SUMMARY-1" in seen["head"]                  # summarised the folded head
    assert len(msgs) <= after_one + 1                   # projection back down
    assert len(log.read(s["id"])) > rows_before         # log grew
    assert "SUMMARY-2" in str(msgs) and "SUMMARY-1" not in str(msgs)
    assert "ask 0" in str(log.read(s["id"]))            # raw history still queryable


def test_fold_picks_the_latest_mark_regardless_of_list_order(agent):
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    emit = lambda t, **p: log.append(s["id"], t, **p)    # noqa: E731
    A = dict(agent, model={"id": "m"})
    _long_history(s["id"], 8)
    compact.compact(agent=A, events=log.read(s["id"]), emit=emit,
                    model_call=lambda m, d, model=None, **k: Reply(text="OLD"))
    _long_history(s["id"], 8)
    compact.compact(agent=A, events=log.read(s["id"]), emit=emit,
                    model_call=lambda m, d, model=None, **k: Reply(text="NEW"))
    shuffled = list(reversed(log.read(s["id"])))         # hostile ordering
    assert "NEW" in str(to_messages(agent, shuffled))


# ---- read paths: the compaction boundary is also a read boundary
def test_read_for_model_is_equivalent_to_reading_everything(agent):
    """The optimisation must be invisible. If narrowing the read changed the
    projection, it would be a correctness bug wearing a performance costume."""
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    emit = lambda t, **p: log.append(s["id"], t, **p)      # noqa: E731
    _long_history(s["id"], 10)
    compact.compact(agent=dict(agent, model={"id": "m"}), events=log.read(s["id"]),
                    emit=emit, model_call=lambda m, d, model=None, **k: Reply(text="S"))
    _long_history(s["id"], 3)

    assert to_messages(agent, log.read_for_model(s["id"])) == \
           to_messages(agent, log.read(s["id"]))


def test_read_for_model_narrows_only_after_a_compaction(agent):
    from harness import compact
    s = sessions.create(agent_id=agent["id"])
    _long_history(s["id"], 8)
    assert len(log.read_for_model(s["id"])) == len(log.read(s["id"]))

    compact.compact(agent=dict(agent, model={"id": "m"}), events=log.read(s["id"]),
                    emit=lambda t, **p: log.append(s["id"], t, **p),
                    model_call=lambda m, d, model=None, **k: Reply(text="S"))
    assert len(log.read_for_model(s["id"])) < len(log.read(s["id"]))


def test_totals_are_summed_in_sql(agent):
    s = sessions.create(agent_id=agent["id"])
    for _ in range(5):
        log.append(s["id"], "span.model_request_end",
                   model_usage={"input_tokens": 100, "output_tokens": 7})
    assert log.totals(s["id"]) == {"input_tokens": 500, "output_tokens": 35}


def test_read_after_cursor_is_incremental(agent):
    s = sessions.create(agent_id=agent["id"])
    _long_history(s["id"], 5)
    all_ = log.read(s["id"])
    tail = log.read(s["id"], after=all_[3]["processed_at"])
    assert len(tail) == len(all_) - 4
    assert tail[0]["id"] == all_[4]["id"]


# ---- fencing: a worker that lost its lease must stop writing
def test_a_worker_that_lost_its_lease_writes_nothing_more(agent, monkeypatch):
    """Without fencing, a turn outliving its lease keeps appending while a second
    worker -- having legitimately claimed the session -- appends too, and the two
    interleave in one log."""
    monkeypatch.setattr("harness.step.client.call",
                        lambda m, d, model=None, **k: Reply(text="ok"))
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    assert worker.start_turn(s["id"])

    # someone else takes the session mid-turn
    db.q("UPDATE sessions SET lease_owner = 'other-worker' WHERE id = %s", s["id"])

    assert worker.drive(s["id"]) == "lease_lost"
    types = [e["type"] for e in log.read(s["id"])]
    assert "session.status_running" not in types     # refused at the first write
    assert "session.error" not in types              # and did not editorialise
    assert sessions.get(s["id"])["lease_owner"] == "other-worker"   # left alone


def test_heartbeat_reports_loss_rather_than_failing_silently(agent):
    s = sessions.create(agent_id=agent["id"])
    assert sessions.claim(s["id"], "mine")
    assert sessions.heartbeat(s["id"], "mine") is True
    assert sessions.heartbeat(s["id"], "not-mine") is False


# ---- the harness contract (docs/HARNESS.md)
def test_the_pure_half_cannot_reach_the_store():
    """What keeps step() stateless is not a folder -- folders enforce nothing --
    it is that these four files CANNOT read the database. Everything needed to
    continue therefore has to be in `events`, structurally rather than by
    promise."""
    import pathlib
    here = pathlib.Path(__file__).resolve().parent.parent
    for mod in ("step", "compact", "client", "tools"):
        src = (here / "harness" / f"{mod}.py").read_text()
        for forbidden in ("from store", "import store", "from sandbox", "import sandbox"):
            assert forbidden not in src, f"harness/{mod}.py reaches for {forbidden}"


def test_the_local_sandbox_satisfies_the_sandbox_contract():
    """Four operations, written down in sandbox/__init__.py so that swapping in
    a real provider is a checkable claim rather than a hopeful one."""
    import sandbox
    from sandbox import local
    for name in sandbox.REQUIRED:
        assert callable(getattr(local, name, None)), f"local sandbox lacks {name}()"


def test_step_makes_exactly_one_model_request(agent):
    """One step is one request. The loop belongs to whoever owns the session."""
    from harness import step as step_mod
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "user.message", content=[{"type": "text", "text": "hi"}])
    tid = sessions.primary_thread(s["id"])["id"]
    m = stub(Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                               "input": {"command": "echo one"}}]),
             Reply(text="done"))
    stop = step_mod.step(agent=s["agent_snapshot"], events=log.read(s["id"]),
                         tools=registry_for(s),
                         emit=lambda t, **p: log.append(s["id"], t, thread_id=tid, **p),
                         model_call=m)
    assert stop == "tool_use"        # the caller decides whether to go again
    assert len(m.seen) == 1
    assert [e["type"] for e in log.read(s["id"])].count("span.model_request_start") == 1


def test_every_attempt_gets_its_own_span(agent):
    """The bug this closes: retrying inside one span meant N billed requests
    recorded as one, so the usage of every attempt but the winner was paid for
    and never written down."""
    from harness.client import ModelUnavailable
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])
    calls = {"n": 0}

    def flaky(messages, defs, model=None, **kw):
        calls["n"] += 1
        if calls["n"] < 3:
            raise ModelUnavailable("model 502: down", status=502)
        return Reply(text="third time")

    worker.BACKOFF = 1.0
    assert run(s["id"], flaky) == "end_turn"
    evs = log.read(s["id"])
    starts = [e for e in evs if e["type"] == "span.model_request_start"]
    ends = [e for e in evs if e["type"] == "span.model_request_end"]
    assert len(starts) == len(ends) == 3 == calls["n"]
    assert sum(1 for e in ends if (e["payload"] or {}).get("is_error")) == 2


def test_backoff_does_not_go_deaf_to_an_interrupt():
    """A plain sleep sits between the two points an interrupt can be observed,
    so honouring a provider's Retry-After would make cancel do nothing for as
    long as the provider asked for."""
    import time
    t0 = time.monotonic()
    worker._sleep(5.0, lambda: True)
    assert time.monotonic() - t0 < 0.5


def test_a_timeout_is_not_retried_as_freely_as_a_rate_limit(agent):
    """A timeout after generation was probably billed in full. Retrying it the
    usual number of times pays for the same tokens again."""
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])
    calls = {"n": 0}

    def times_out(messages, defs, model=None, **kw):
        calls["n"] += 1
        raise client_mod.classify(None, "model unreachable: timed out")

    worker.BACKOFF = 1.0
    assert run(s["id"], times_out) == "error"
    assert calls["n"] == 2                     # not MAX_ATTEMPTS
    resched = [e for e in log.read(s["id"]) if e["type"] == "session.status_rescheduled"]
    assert resched and resched[0]["payload"]["maybe_charged"] is True


# ---- activities (docs/TEMPORAL.md). No server: these are plain functions.
def _turn(s):
    from harness.activities import TurnInput
    return TurnInput(s["id"], sessions.primary_thread(s["id"])["id"])


def test_call_model_is_idempotent_on_its_key(agent, monkeypatch):
    """Temporal delivers at least once: an activity can succeed, its worker die
    before reporting completion, and run again. For this one that is a second
    billed request, so the key has to make the second call free."""
    from harness import activities as act
    calls = {"n": 0}

    def once(messages, defs, model=None, **kw):
        calls["n"] += 1
        return Reply(text="answer", usage={"input_tokens": 11, "output_tokens": 3})

    monkeypatch.setattr("harness.activities.client.call", once)
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "user.message", content=[{"type": "text", "text": "hi"}])
    i = _turn(s)
    k = act.CallModelInput(s["id"], i.thread_id, "run-1:0")

    first = act.call_model(k)
    second = act.call_model(k)
    assert calls["n"] == 1                       # the model was not asked twice
    assert second == first                       # and the answer is the same one
    ends = [e for e in log.read(s["id"]) if e["type"] == "span.model_request_end"]
    assert len(ends) == 1


def test_a_different_key_is_a_different_request(agent, monkeypatch):
    from harness import activities as act
    calls = {"n": 0}

    def counting(messages, defs, model=None, **kw):
        calls["n"] += 1
        return Reply(text=f"answer {calls['n']}")

    monkeypatch.setattr("harness.activities.client.call", counting)
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "user.message", content=[{"type": "text", "text": "hi"}])
    i = _turn(s)
    act.call_model(act.CallModelInput(s["id"], i.thread_id, "run-1:0"))
    act.call_model(act.CallModelInput(s["id"], i.thread_id, "run-1:1"))
    assert calls["n"] == 2


def test_run_tool_never_runs_the_command_twice(agent):
    """The double execution the whole design is arranged to avoid. A logged
    result means the side effect already happened."""
    from harness import activities as act
    s = sessions.create(agent_id=agent["id"])
    i = _turn(s)
    use = log.append(s["id"], "agent.tool_use", name="bash",
                     input={"command": "echo hello >> counted.txt"}, call_id="c1")
    a = act.run_tool(act.RunToolInput(s["id"], i.thread_id, use["id"]))
    b = act.run_tool(act.RunToolInput(s["id"], i.thread_id, use["id"]))
    assert a == b
    results = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"]
    assert len(results) == 1
    read = act.run_tool(act.RunToolInput(s["id"], i.thread_id, log.append(
        s["id"], "agent.tool_use", name="bash",
        input={"command": "cat counted.txt"}, call_id="c2")["id"]))
    text = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"][-1]
    assert text["payload"]["content"][0]["text"].count("hello") == 1
    assert read.is_error is False


def test_open_and_close_turn_are_idempotent(agent):
    from harness import activities as act
    s = sessions.create(agent_id=agent["id"])
    i = _turn(s)
    act.open_turn(i)
    act.open_turn(i)
    types = [e["type"] for e in log.read(s["id"])]
    assert types.count("session.status_running") == 1
    act.close_turn(act.CloseTurnInput(s["id"], i.thread_id, {"type": "end_turn"}))
    act.close_turn(act.CloseTurnInput(s["id"], i.thread_id, {"type": "end_turn"}))
    types = [e["type"] for e in log.read(s["id"])]
    assert types.count("session.status_idle") == 1
    assert sessions.get(s["id"])["status"] == "idle"


def test_apply_input_stops_at_an_interrupt(agent):
    from harness import activities as act
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "one"}])
    log.queue(s["id"], "user.interrupt")
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "two"}])
    r = act.apply_input(_turn(s))
    assert r.applied == 1 and r.interrupted is True
    assert [q["type"] for q in log.pending(s["id"])] == ["user.interrupt", "user.message"]


def test_the_activities_compose_into_a_turn(agent, monkeypatch):
    """What the workflow does, driven by hand: the same sequence of activities,
    with no Temporal in the room. If this passes, the workflow is only
    scheduling."""
    from harness import activities as act
    replies = iter([Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                       "input": {"command": "echo composed"}}]),
                    Reply(text="done")])
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: next(replies))
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    i = _turn(s)

    snap = act.open_turn(i)
    assert snap.sandbox_alive
    act.close_dangling(i)
    act.apply_input(i)
    stop = "end_turn"
    for n in range(8):
        r = act.call_model(act.CallModelInput(s["id"], i.thread_id, f"run:{n}"))
        if not r.tool_use_event_ids:
            stop = r.stop_reason
            break
        for t in r.tool_use_event_ids:
            act.run_tool(act.RunToolInput(s["id"], i.thread_id, t))
    usage = act.close_turn(act.CloseTurnInput(s["id"], i.thread_id, {"type": stop}))

    types = [e["type"] for e in log.read(s["id"])]
    assert stop == "end_turn"
    assert types.count("span.model_request_start") == 2
    assert types.count("agent.tool_use") == types.count("agent.tool_result") == 1
    assert types[-1] == "session.status_idle"
    assert isinstance(usage.input_tokens, int)
    assert log.unanswered_tool_uses(s["id"]) == []


def test_the_session_bracket_is_an_aggregate_over_threads(agent):
    """Verified against a live multiagent session: the coordinator went idle for
    two seconds while its child worked, and no session.status_idle was emitted
    until the child finished too. Usage follows every thread idle; the session
    bracket closes only for the last thread out."""
    from harness import activities as act
    from store import ids
    s = sessions.create(agent_id=agent["id"])
    i = _turn(s)
    act.open_turn(i)
    assert sessions.get(s["id"])["status"] == "running"

    # a second thread, still working
    other = ids.thread()
    db.q("""INSERT INTO session_threads (id, session_id, parent_thread_id, agent_name,
                                         agent_snapshot, status)
            VALUES (%s, %s, %s, 'child', '{}', 'running')""", other, s["id"], i.thread_id)

    act.close_turn(act.CloseTurnInput(s["id"], i.thread_id, {"type": "end_turn"}))
    types = [e["type"] for e in log.read(s["id"])]
    assert "session.thread_status_idle" in types
    assert "session.usage" in types
    assert "session.status_idle" not in types          # the child is still running
    assert sessions.get(s["id"])["status"] == "running"

    # last one out closes the bracket -- close_turn marks it idle itself
    act.close_turn(act.CloseTurnInput(s["id"], other, {"type": "end_turn"}))
    assert "session.status_idle" in [e["type"] for e in log.read(s["id"])]
    assert sessions.get(s["id"])["status"] == "idle"


def test_the_span_end_points_back_at_its_start(agent, monkeypatch):
    """The reference's span carries model_request_start_id. Pairing by pointer
    rather than by position is what makes a start with no end -- spend we were
    billed for and never recorded -- a precise join."""
    from harness import activities as act
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: Reply(text="ok"))
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "user.message", content=[{"type": "text", "text": "hi"}])
    i = _turn(s)
    act.call_model(act.CallModelInput(s["id"], i.thread_id, "k0"))
    evs = log.read(s["id"])
    start = [e for e in evs if e["type"] == "span.model_request_start"][-1]
    end = [e for e in evs if e["type"] == "span.model_request_end"][-1]
    assert end["payload"]["model_request_start_id"] == start["id"]
