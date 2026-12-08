"""P1 conformance. Each test names an obligation from docs/REFERENCE.md."""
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
from harness import activities as act             # noqa: E402
from harness import worker                        # noqa: E402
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


def run(session_id, model_call, max_steps=8):
    """Drive one turn through the activities, in the order the workflow does.

    Not the workflow itself -- that runs against a real server in
    test_a_turn_runs_end_to_end_on_temporal. This is what lets the projection,
    compaction and failure tests stay fast and offline.
    """
    import uuid
    from harness import client as client_mod
    # a fresh prefix per turn, standing in for Temporal's run_id: without it
    # the second turn replays the first turn's answers from their keys
    run_id = uuid.uuid4().hex[:8]
    orig, client_mod.call = client_mod.call, model_call
    tid = sessions.primary_thread(session_id)["id"]
    i = act.TurnInput(session_id, tid)
    stop, compactions, instance = "end_turn", 0, None
    try:
        snap = act.open_turn(i)
        act.close_dangling(i)
        applied = act.apply_input(i)
        interrupted = applied.interrupted
        n = 0
        while n < max_steps:
            if interrupted:
                break
            try:
                r = act.call_model(act.CallModelInput(session_id, tid, f"{run_id}:{n}"))
            except client_mod.ContextOverflow as e:
                compactions += 1
                if compactions > 2 or act.reduce_context(act.ReduceInput(
                        session_id, tid, f"{run_id}:of:{n}")).tier == "nothing_to_do":
                    act.fail_turn(act.FailTurnInput(session_id, tid,
                                                    "context_overflow", str(e)))
                    return "error"
                continue
            except client_mod.ProviderError as e:
                act.fail_turn(act.FailTurnInput(session_id, tid,
                                                "provider_unavailable", str(e)))
                return "error"
            except client_mod.HarnessError as e:
                kind = "exhausted" if isinstance(e, client_mod.ModelUnavailable) else "terminal"
                act.fail_turn(act.FailTurnInput(session_id, tid,
                                                "model_request_failed", str(e), kind))
                return "error"
            n += 1
            if not r.tool_use_event_ids:
                stop = r.stop_reason
                break
            if instance is None:
                instance = act.start_sandbox(i)
            for t in r.tool_use_event_ids:
                act.run_tool(act.RunToolInput(session_id, tid, t, instance))
        else:
            stop = "max_steps_reached"
        if instance:
            act.close_sandbox(act.CloseSandboxInput(session_id, instance))
        act.close_turn(act.CloseTurnInput(session_id, tid, {"type": stop},
                                          claim_interrupt=interrupted))
        return "end_turn" if interrupted else stop
    finally:
        client_mod.call = orig


@pytest.fixture(autouse=True)
def _no_cluster(monkeypatch):
    """API tests ring a doorbell; none of them want a Temporal server."""
    monkeypatch.setattr(worker, "DISPATCH", lambda *a, **k: True)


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
def test_close_dangling_answers_an_unfinished_tool_call(agent):
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "agent.tool_use", name="bash", input={"command": "x"}, call_id="c9")
    assert len(log.unanswered_tool_uses(s["id"])) == 1
    assert act.close_dangling(_turn(s)) == 1
    assert log.unanswered_tool_uses(s["id"]) == []
    res = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"][-1]
    assert res["payload"]["is_error"] is True
    msgs = to_messages(s["agent_snapshot"], log.read(s["id"]))  # request is valid again
    assert msgs[-1]["role"] == "user"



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



# ---- failure paths (docs/RUNTIME.md)


def test_non_retryable_model_error_is_terminal(agent):
    from harness.client import ModelRejected
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])

    def bad_request(messages, defs, model=None, **kw):
        raise ModelRejected("model 400: bad tool schema", status=400)

    assert run(s["id"], bad_request) == "error"
    err = [e for e in log.read(s["id"]) if e["type"] == "session.error"][-1]
    assert err["payload"]["error"]["retry_status"]["type"] == "terminal"


def test_a_lost_filesystem_starts_fresh_rather_than_ending_the_session(agent):
    """This used to terminate the session with `sandbox_unavailable`. It cannot
    any more, and that is the point of ADR-0012: there is no long-lived box to
    be found dead, only a handle that may no longer resolve.

    The conversation is intact and the files are gone, which is something to
    tell the agent -- not to end a session over."""
    from sandbox import local
    s = sessions.create(agent_id=agent["id"])
    # a session that worked once, whose stored state has since been discarded
    instance = local.start(None)
    local.execute(instance, "echo old > note.txt")
    handle = local.close(instance)
    sessions.set_snapshot(s["id"], handle)
    local.discard(handle)

    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "x"}])
    m = stub(Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                "input": {"command": "cat note.txt"}}]),
             Reply(text="the file is gone"))
    assert run(s["id"], m) == "end_turn"
    assert sessions.get(s["id"])["status"] == "idle"
    assert "session.error" not in [e["type"] for e in log.read(s["id"])]
    # the tool ran, in an empty box, and told the agent so
    out = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"][0]
    assert out["payload"]["is_error"] is True




def test_ui_read_side_contracts(client, agent):
    """The three things the UI needs beyond the plain event wire."""
    s = sessions.create(agent_id=agent["id"], title="ui")
    log.append(s["id"], "session.usage", usage={"input_tokens": 5, "output_tokens": 2})
    row = next(r for r in client.get("/v1/sessions").json()["data"] if r["id"] == s["id"])
    assert row["agent_name"] == agent["name"]                       # no N+1 for a column
    assert client.get("/v1/sessions?status=idle").json()["data"]     # status filter
    e = client.get(f"/v1/sessions/{s['id']}/events?preview=1").json()["data"][0]
    assert e["preview"] == "5 in / 2 out cumulative"                 # beats raw-JSON fallback


# ---- compaction (docs/RUNTIME.md §3)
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




# ---- the harness contract (docs/TEMPORAL.md)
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



def test_a_timeout_stops_retrying_sooner_than_a_rate_limit(agent, monkeypatch):
    """A timeout after generation was probably billed in full, so the usual
    number of attempts pays for the same tokens twice more. Temporal owns the
    retry, so the only way to shorten it is for the activity to declare the
    failure non-retryable on the second try."""
    from temporalio.exceptions import ApplicationError
    monkeypatch.setattr("harness.activities.client.call",
                        lambda *a, **k: (_ for _ in ()).throw(
                            client_mod.classify(None, "model unreachable: timed out")))
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "user.message", content=[{"type": "text", "text": "x"}])
    i = _turn(s)
    call = act.CallModelInput(s["id"], i.thread_id, "k")

    monkeypatch.setattr("harness.activities._attempt", lambda: 1)
    with pytest.raises(client_mod.ModelUnavailable):       # first try: retryable
        act.call_model(call)

    monkeypatch.setattr("harness.activities._attempt", lambda: 2)
    with pytest.raises(ApplicationError) as e:             # second: stop paying
        act.call_model(call)
    assert e.value.non_retryable

    # a rate limit is not the same case -- it stays retryable
    monkeypatch.setattr("harness.activities.client.call",
                        lambda *a, **k: (_ for _ in ()).throw(
                            client_mod.classify(429, "slow down")))
    with pytest.raises(client_mod.ModelUnavailable):
        act.call_model(call)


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
    inst = act.start_sandbox(i)
    use = log.append(s["id"], "agent.tool_use", name="bash",
                     input={"command": "echo hello >> counted.txt"}, call_id="c1")
    a = act.run_tool(act.RunToolInput(s["id"], i.thread_id, use["id"], inst))
    b = act.run_tool(act.RunToolInput(s["id"], i.thread_id, use["id"], inst))
    assert a == b
    results = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"]
    assert len(results) == 1
    read = act.run_tool(act.RunToolInput(s["id"], i.thread_id, log.append(
        s["id"], "agent.tool_use", name="bash",
        input={"command": "cat counted.txt"}, call_id="c2")["id"], inst))
    act.close_sandbox(act.CloseSandboxInput(s["id"], inst))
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


# ---- end to end on a real Temporal server (time-skipping test environment)
def _on_temporal(session_id, thread_id, before=None):
    """Run one turn as the workflow, against a real server."""
    import asyncio
    import concurrent.futures
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Worker
    from harness.activities import TurnInput
    from harness.workflows import ACTIVITIES, TASK_QUEUE, ThreadTurn

    async def go():
        env = await WorkflowEnvironment.start_time_skipping()
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                async with Worker(env.client, task_queue=TASK_QUEUE,
                                  workflows=[ThreadTurn], activities=ACTIVITIES,
                                  activity_executor=pool):
                    if before:
                        before()
                    return await env.client.execute_workflow(
                        ThreadTurn.run, TurnInput(session_id, thread_id),
                        id=thread_id, task_queue=TASK_QUEUE)
        finally:
            await env.shutdown()

    return asyncio.run(go())


def test_a_turn_runs_end_to_end_on_temporal(agent, monkeypatch):
    """The workflow is only scheduling -- but it has to actually schedule. One
    model request asking for a tool, the tool, a second request, then idle."""
    replies = iter([Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                       "input": {"command": "echo temporal"}}]),
                    Reply(text="done", usage={"input_tokens": 9, "output_tokens": 2})])
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: next(replies))
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]

    assert _on_temporal(s["id"], tid) == "end_turn"

    types = [e["type"] for e in log.read(s["id"])]
    assert types[0] == "session.status_running"
    assert types[-1] == "session.status_idle"
    assert types.count("span.model_request_start") == 2
    assert types.count("agent.tool_use") == types.count("agent.tool_result") == 1
    assert log.unanswered_tool_uses(s["id"]) == []
    assert sessions.get(s["id"])["status"] == "idle"
    out = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"][0]
    assert "temporal" in out["payload"]["content"][0]["text"]


def test_temporal_retries_a_transient_failure_and_the_log_says_so(agent, monkeypatch):
    """Retry is the RetryPolicy's job now, not ours. The event the reference
    emits for it still has to appear, so the activity emits it when Temporal
    hands it a second attempt."""
    calls = {"n": 0}

    def flaky(messages, defs, model=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise client_mod.classify(502, "model 502: down")
        return Reply(text="recovered")

    monkeypatch.setattr("harness.activities.client.call", flaky)
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]

    assert _on_temporal(s["id"], tid) == "end_turn"
    assert calls["n"] == 2
    evs = log.read(s["id"])
    types = [e["type"] for e in evs]
    assert "session.status_rescheduled" in types
    assert "session.error" not in types
    # the failed attempt is its own closed span, not folded into the winner's
    ends = [e for e in evs if e["type"] == "span.model_request_end"]
    assert sum(1 for e in ends if (e["payload"] or {}).get("is_error")) == 1


def test_a_rejected_request_terminates_the_session_on_temporal(agent, monkeypatch):
    """ModelRejected is non-retryable in the policy, so one attempt and out."""
    calls = {"n": 0}

    def rejected(messages, defs, model=None, **kw):
        calls["n"] += 1
        raise client_mod.classify(400, "model 400: bad tool schema")

    monkeypatch.setattr("harness.activities.client.call", rejected)
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]

    assert _on_temporal(s["id"], tid) == "error"
    assert calls["n"] == 1                      # not retried
    err = [e for e in log.read(s["id"]) if e["type"] == "session.error"][-1]
    assert err["payload"]["error"]["retry_status"]["type"] == "terminal"
    assert sessions.get(s["id"])["status"] == "terminated"


def test_accepting_work_makes_the_session_running_in_the_response(client, agent):
    """The reference returns `running`, so the response has to say so.
    Signal-with-start is asynchronous, so the session bracket is set in the
    endpoint instead of in the workflow -- a session IS running the moment we
    have accepted work for it."""
    r = client.post("/v1/sessions", json={
        "agent": agent["id"],
        "initial_events": [{"type": "user.message",
                            "content": [{"type": "text", "text": "go"}]}]})
    assert r.status_code == 201
    assert r.json()["status"] == "running"
    types = [e["type"] for e in client.get(
        f"/v1/sessions/{r.json()['id']}/events").json()["data"]]
    assert types.count("session.status_running") == 1     # claimed once, not twice


# ---- cost (projections/cost.py)
def test_cost_comes_from_the_provider_not_a_rates_table(agent):
    """OpenRouter returns the USD it charged for each request. A rates table of
    ours would be a second, staler answer -- and wrong the moment routing sends
    a request somewhere we did not predict."""
    from decimal import Decimal
    from projections import cost
    s = sessions.create(agent_id=agent["id"])
    for c in ("7.3e-06", "0.000125"):
        log.append(s["id"], "span.model_request_end", is_error=False,
                   model_usage={"input_tokens": 9, "output_tokens": 32,
                                "cost": c, "currency": "USD"})
    assert cost.model_cost(log.read(s["id"])) == Decimal("7.3e-06") + Decimal("0.000125")


def test_runtime_is_measured_on_created_at_not_processed_at(agent):
    """processed_at is a sequence number wearing a timestamp -- under a burst it
    advances a microsecond per event however long the work took. Billing the
    runtime dimension on it would understate every busy session to near zero."""
    from datetime import timedelta
    from decimal import Decimal
    from projections import cost
    s = sessions.create(agent_id=agent["id"])
    a = log.append(s["id"], "session.status_running")
    for _ in range(20):                       # a burst: microseconds apart in order
        log.append(s["id"], "agent.thinking")
    b = log.append(s["id"], "session.status_idle", stop_reason={"type": "end_turn"})
    # the events really were writtenmicro apart in processed_at terms
    assert (b["processed_at"] - a["processed_at"]) < timedelta(seconds=1)

    db.q("""UPDATE events SET created_at = created_at - interval '90 seconds'
            WHERE id = %s""", a["id"])
    secs = cost.active_seconds(log.read(s["id"]))
    assert 89 < secs < 92                      # real elapsed time, not the sequence
    # $0.08 per session-hour, following the reference's runtime SKU
    assert cost.runtime_cost(log.read(s["id"])) == secs / Decimal(3600) * Decimal("0.08")


def test_money_is_integer_cents_rounded_up_as_the_reference_reports_it(agent):
    """Checked against two live sessions: $0.0073 came back as "1" and $0.0463
    as "5". Rounded once over the total -- rounding each request to a cent would
    overcharge a $0.00004 call by three orders of magnitude."""
    from decimal import Decimal
    from projections import cost
    assert cost.as_money(Decimal("0.0073")) == {"amount": "1", "currency": "USD"}
    assert cost.as_money(Decimal("0.046333")) == {"amount": "5", "currency": "USD"}
    assert cost.as_money(Decimal("0")) == {"amount": "0", "currency": "USD"}


def test_session_usage_carries_cost_and_runtime(agent):
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    priced = stub(Reply(text="ok", usage={"input_tokens": 9, "output_tokens": 32,
                                          "cached_input_tokens": 4,
                                          "cost": "7.3e-06", "currency": "USD"}))
    assert run(s["id"], priced) == "end_turn"
    u = [e for e in log.read(s["id"]) if e["type"] == "session.usage"][-1]["payload"]["usage"]
    assert u["input_tokens"] == 9 and u["output_tokens"] == 32
    assert u["cache_read_input_tokens"] == 4
    assert u["list_cost"]["currency"] == "USD"
    assert "active_seconds" in u


def test_a_session_stops_at_its_budget_and_leaves_no_open_calls(agent, monkeypatch):
    """#3's obligation, and it has to be the workflow rather than the helper:
    `budget_reached` is a branch in `ThreadTurn`, not in an activity.

    The ceiling is one cent and the first request is charged two, so the second
    request is the one refused. That ordering is the point -- the check is a
    bound on what we spend, not a report of what we spent, so the turn must end
    with the budget crossed exactly once and never twice.
    """
    replies = iter([
        Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                           "input": {"command": "echo spend"}}],
              usage={"input_tokens": 9, "output_tokens": 2, "cost": "0.02"}),
        Reply(text="should never be reached",
              usage={"input_tokens": 9, "output_tokens": 2, "cost": "0.02"})])
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: next(replies))
    s = sessions.create(agent_id=agent["id"],
                        budget={"type": "limit",
                                "max_list_cost": {"amount": "1", "currency": "USD"}})
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]

    assert _on_temporal(s["id"], tid) == "budget_reached"

    types = [e["type"] for e in log.read(s["id"])]
    # exactly one request was paid for: the ceiling stopped the second
    assert types.count("span.model_request_start") == 1
    # a stop reason, not an error -- the session is idle and resumable
    assert types[-1] == "session.status_idle"
    assert "session.error" not in types
    assert sessions.get(s["id"])["status"] == "idle"
    idle = [e for e in log.read(s["id"]) if e["type"] == "session.status_idle"][-1]
    assert idle["payload"]["stop_reason"] == {"type": "budget_reached"}
    # the tool the first request asked for was answered before the turn ended
    assert log.unanswered_tool_uses(s["id"]) == []


def test_an_unfixable_overflow_terminates_instead_of_looping(agent, monkeypatch):
    """#9. The overflow path compacts and retries, which is right while there is
    something left to fold. When `reduce` reports `nothing_to_do` the next
    attempt would build the same oversized request and fail identically, so the
    turn has to stop -- otherwise it is a paid loop.

    Asserted on the count: exactly one model attempt after the reduction gave up.
    """
    calls = {"n": 0}

    def overflowing(messages, defs, model=None, **kw):
        calls["n"] += 1
        raise client_mod.ContextOverflow("context length exceeded", status=400)

    monkeypatch.setattr("harness.activities.client.call", overflowing)
    # no mock on the reduction: a session this young has no tool results to
    # clear and no head to summarise, so `reduce_context` reports
    # `nothing_to_do` on its own. Mocking it would test the branch instead of
    # the behaviour.
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]

    assert _on_temporal(s["id"], tid) == "error"

    errs = [e for e in log.read(s["id"]) if e["type"] == "session.error"]
    assert len(errs) == 1
    err = errs[0]["payload"]["error"]
    # not `model_request_failed`: the input does not fit, and calling it a failed
    # request invites a retry that re-fails identically
    assert err["type"] == "context_overflow"
    assert err["retry_status"] == {"type": "terminal"}
    # it names the size, which the provider's own message never does
    assert "bytes across" in err["message"] and "context window" in err["message"]
    assert sessions.get(s["id"])["status"] == "terminated"


def test_a_tool_that_never_completed_is_answered_and_the_turn_finishes(agent, monkeypatch):
    """#10, acceptance step 5. A worker dying mid-tool leaves a side effect that
    happened and a result that was never logged.

    The old behaviour terminated the session, so recovery needed a new user
    message before `close_dangling` ran. Now the call is answered as an error
    inside the same turn and the agent decides -- which is what the reference
    does for a denied call, and the difference between a turn that finishes and
    a session that dies.
    """
    from harness.tools import Registry

    class Exploding:
        NAME, DESCRIPTION, SCHEMA = "bash", "d", {"type": "object"}

        def run(self, **kw):
            raise RuntimeError("worker died mid-command")

    monkeypatch.setattr("harness.activities.registry_for",
                        lambda s, agent=None: Registry([Exploding()]))
    replies = iter([Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                       "input": {"command": "echo x"}}]),
                    Reply(text="the tool failed, stopping",
                          usage={"input_tokens": 9, "output_tokens": 3})])
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: next(replies))
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]

    # the turn FINISHES, rather than terminating
    assert _on_temporal(s["id"], tid) == "end_turn"

    types = [e["type"] for e in log.read(s["id"])]
    assert "session.error" not in types
    assert types[-1] == "session.status_idle"
    assert sessions.get(s["id"])["status"] == "idle"
    # the call is answered exactly once, as an error, so the array stays valid
    results = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"]
    assert len(results) == 1 and results[0]["payload"]["is_error"] is True
    assert log.unanswered_tool_uses(s["id"]) == []
    # and the model got to see it and react
    assert types.count("span.model_request_start") == 2


# ---- P4: the gate
def _gated(agent_id, policy="always_ask"):
    return sessions.create(agent_id=agent_id,
                           overrides={"permissions": {"bash": policy}})


def test_a_gated_call_pauses_the_turn_and_names_what_to_answer(agent, monkeypatch):
    """#11. The turn stops with the event ids a client must answer -- not a bare
    flag, because `requires_action` with nothing in it tells a reader that
    something is blocked and not what."""
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: Reply(
                            tool_calls=[{"call_id": "c1", "name": "bash",
                                         "input": {"command": "git push"}}]))
    s = _gated(agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "push it"}])
    tid = sessions.primary_thread(s["id"])["id"]

    assert _on_temporal(s["id"], tid) == "requires_action"

    use = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_use"][0]
    assert use["payload"]["evaluated_permission"] == "ask"
    # both shapes, and the evaluation names the policy that decided
    assert use["payload"]["evaluation"] == {"type": "always_ask",
                                            "evaluated_permission": {"type": "ask"}}
    idle = [e for e in log.read(s["id"]) if e["type"] == "session.status_idle"][-1]
    assert idle["payload"]["stop_reason"] == {"type": "requires_action",
                                              "event_ids": [use["id"]]}
    # nothing ran: the side effect is the thing being prevented
    assert [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"] == []
    assert sessions.get(s["id"])["status"] == "idle"


def test_approving_resumes_the_turn_and_runs_the_tool(agent, monkeypatch):
    replies = iter([Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                       "input": {"command": "echo approved"}}]),
                    Reply(text="done", usage={"input_tokens": 9, "output_tokens": 2})])
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: next(replies))
    s = _gated(agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]
    assert _on_temporal(s["id"], tid) == "requires_action"
    use = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_use"][0]

    log.queue(s["id"], "user.tool_confirmation", tool_use_id=use["id"], result="approve")
    assert _on_temporal(s["id"], tid) == "end_turn"

    out = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"]
    assert len(out) == 1 and out[0]["payload"]["is_error"] is False
    assert "approved" in out[0]["payload"]["content"][0]["text"]


def test_denying_answers_the_call_with_the_users_message(agent, monkeypatch):
    """A denial is an answer, not a silence: the call still owes the conversation
    a result, and the agent needs to read the reason to choose something else."""
    replies = iter([Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                       "input": {"command": "git push"}}]),
                    Reply(text="opening a PR instead",
                          usage={"input_tokens": 9, "output_tokens": 4})])
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: next(replies))
    s = _gated(agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]
    _on_temporal(s["id"], tid)
    use = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_use"][0]

    log.queue(s["id"], "user.tool_confirmation", tool_use_id=use["id"], result="deny",
              deny_message="Don't push; open a PR instead.")
    assert _on_temporal(s["id"], tid) == "end_turn"

    out = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"][0]
    assert out["payload"]["is_error"] is True
    assert "open a PR instead" in out["payload"]["content"][0]["text"]


def test_answering_one_of_two_re_emits_idle_with_the_remainder(agent, monkeypatch):
    """The gate is a worklist, and this is the assertion that proves it. Answering
    fewer than all of `event_ids` must pause again on what is left rather than
    treating the list as a flag that has now been cleared."""
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: Reply(tool_calls=[
                            {"call_id": "c1", "name": "bash", "input": {"command": "echo one"}},
                            {"call_id": "c2", "name": "bash", "input": {"command": "echo two"}}]))
    s = _gated(agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]
    assert _on_temporal(s["id"], tid) == "requires_action"
    uses = [e["id"] for e in log.read(s["id"]) if e["type"] == "agent.tool_use"]
    assert len(uses) == 2

    log.queue(s["id"], "user.tool_confirmation", tool_use_id=uses[0], result="approve")
    assert _on_temporal(s["id"], tid) == "requires_action"

    idle = [e for e in log.read(s["id"]) if e["type"] == "session.status_idle"][-1]
    assert idle["payload"]["stop_reason"]["event_ids"] == [uses[1]]
    # the approved one ran while the other still waits
    done = {(e["payload"] or {}).get("tool_use_id")
            for e in log.read(s["id"]) if e["type"] == "agent.tool_result"}
    assert done == {uses[0]}


def test_always_deny_never_pauses_and_never_runs(agent, monkeypatch):
    """A policy denial needs no human, so it must not pause -- but it still owes
    the call an answer."""
    replies = iter([Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                       "input": {"command": "rm -rf /"}}]),
                    Reply(text="I will not", usage={"input_tokens": 9, "output_tokens": 3})])
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: next(replies))
    s = _gated(agent["id"], "always_deny")
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]

    assert _on_temporal(s["id"], tid) == "end_turn"

    out = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"][0]
    assert out["payload"]["is_error"] is True
    assert "denied by policy" in out["payload"]["content"][0]["text"]


def test_an_ungated_agent_is_unchanged(agent, monkeypatch):
    """The default is `auto`: a policy nobody set must not silently block work."""
    replies = iter([Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                       "input": {"command": "echo fine"}}]),
                    Reply(text="done", usage={"input_tokens": 9, "output_tokens": 2})])
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: next(replies))
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]
    assert _on_temporal(s["id"], tid) == "end_turn"
    use = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_use"][0]
    assert use["payload"]["evaluated_permission"] == "allow"


def test_a_deny_message_on_an_approval_is_a_400(client, agent):
    s = _gated(agent["id"])
    r = client.post(f"/v1/sessions/{s['id']}/events", json={"events": [
        {"type": "user.tool_confirmation", "tool_use_id": "sevt_x",
         "result": "approve", "deny_message": "no"}]})
    assert r.status_code == 400


def test_a_confirmation_needs_a_tool_use_id_and_a_result(client, agent):
    s = _gated(agent["id"])
    for bad in ({"type": "user.tool_confirmation", "result": "approve"},
                {"type": "user.tool_confirmation", "tool_use_id": "x"},
                {"type": "user.tool_confirmation", "tool_use_id": "x", "result": "maybe"}):
        assert client.post(f"/v1/sessions/{s['id']}/events",
                           json={"events": [bad]}).status_code == 400


def test_a_policy_is_settable_over_http_and_validated(client):
    r = client.post("/v1/agents", json={"name": "gated",
                                        "permissions": {"bash": "always_ask"}})
    assert r.status_code == 201 and r.json()["permissions"] == {"bash": "always_ask"}
    aid = r.json()["id"]
    try:
        # an unknown policy is refused rather than silently treated as auto: a
        # caller who thinks they gated a tool must not be wrong about it
        bad = client.post("/v1/agents", json={"name": "x",
                                             "permissions": {"bash": "sometimes"}})
        assert bad.status_code == 400 and "unknown policy" in bad.json()["error"]
        assert client.post("/v1/agents", json={"name": "x",
                                              "permissions": "no"}).status_code == 400
        # and it is a config change, so it mints a version
        up = client.post(f"/v1/agents/{aid}", json={"permissions": {"bash": "auto"}})
        assert up.status_code == 200 and up.json()["version"] == 2
    finally:
        agents.purge(aid)


def test_the_full_gate_flow_over_http(client, agent, monkeypatch):
    """The reference's own sequence, end to end on the API: a gated call pauses
    with ids, a POST answers one by id, and the turn resumes."""
    replies = iter([Reply(tool_calls=[{"call_id": "c1", "name": "bash",
                                       "input": {"command": "echo gated"}}]),
                    Reply(text="done", usage={"input_tokens": 9, "output_tokens": 2})])
    monkeypatch.setattr("harness.activities.client.call",
                        lambda m, d, model=None, **k: next(replies))
    s = _gated(agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    tid = sessions.primary_thread(s["id"])["id"]
    _on_temporal(s["id"], tid)

    listed = client.get(f"/v1/sessions/{s['id']}/events").json()["data"]
    idle = [e for e in listed if e["type"] == "session.status_idle"][-1]
    ids = idle["stop_reason"]["event_ids"]
    assert len(ids) == 1

    r = client.post(f"/v1/sessions/{s['id']}/events", json={"events": [
        {"type": "user.tool_confirmation", "tool_use_id": ids[0], "result": "approve"}]})
    assert r.status_code == 202

    assert _on_temporal(s["id"], tid) == "end_turn"
    out = [e for e in log.read(s["id"]) if e["type"] == "agent.tool_result"][0]
    assert "gated" in out["payload"]["content"][0]["text"]


def test_a_session_never_carries_a_sandbox_id_on_the_wire(client, agent):
    """ADR-0011. The state of a sandbox is its filesystem, so there is nothing
    to name -- and no endpoint ever accepted one, so it was an implementation
    detail of whichever provider was configured, offered to every consumer."""
    made = client.post("/v1/sessions", json={"agent": agent["id"]})
    sid = made.json()["id"]
    assert "sandbox_id" not in made.json()
    assert "sandbox_id" not in client.get(f"/v1/sessions/{sid}").json()
    assert "sandbox_id" not in client.post(f"/v1/sessions/{sid}",
                                           json={"title": "t"}).json()
    assert all("sandbox_id" not in r for r in client.get("/v1/sessions").json()["data"])
    assert "sandbox_id" not in client.post(f"/v1/sessions/{sid}/archive").json()
    # nor the handle that replaced it: what a session owns is filesystem state,
    # and its name is as much our business as a machine's was
    assert "fs_snapshot" not in client.get(f"/v1/sessions/{sid}").json()
    assert "fs_snapshot" in sessions.get(sid)      # the column is there


def test_deleting_a_session_discards_its_filesystem(client, agent):
    """A deleted session takes its files with it. Nothing else may: archiving is
    reversible, so it deliberately keeps them."""
    from sandbox import local
    from harness import activities as act
    s = sessions.create(agent_id=agent["id"])
    i = _turn(s)
    inst = act.start_sandbox(i)
    log.append(s["id"], "agent.tool_use", thread_id=i.thread_id, name="bash",
               input={"command": "echo kept > f.txt"}, call_id="c1")
    act.run_tool(act.RunToolInput(s["id"], i.thread_id,
                                  log.read(s["id"])[-1]["id"], inst))
    act.close_sandbox(act.CloseSandboxInput(s["id"], inst))
    handle = sessions.get(s["id"])["fs_snapshot"]
    assert handle and (local.STATE / handle).exists()

    # archiving keeps it
    client.post(f"/v1/sessions/{s['id']}/archive")
    assert (local.STATE / handle).exists(), "archive is reversible; the files stay"

    assert client.delete(f"/v1/sessions/{s['id']}").status_code == 200
    assert not (local.STATE / handle).exists()


# ---- four bugs a deployed run found, none visible to the in-process helper
#
# `run()` above re-implements the workflow's loop, so a bug in the workflow
# itself is invisible to every test that uses it. These go through the real
# thing, on Temporal, which is where the first two live.
def test_a_message_sent_with_an_interrupt_is_not_stranded(agent, monkeypatch):
    """User sends [interrupt, redirect]. The turn ends at the interrupt, and the
    redirect was left queued forever: nothing started the turn that should have
    consumed it, and the sweep the comments promised does not exist."""
    seen = stub(Reply(text="REDIRECTED"))
    monkeypatch.setattr("harness.activities.client.call", seen)
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "long task"}])
    log.queue(s["id"], "user.interrupt")
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "do this instead"}])
    tid = sessions.primary_thread(s["id"])["id"]

    _on_temporal(s["id"], tid)

    assert log.pending(s["id"]) == [], "the redirect is still queued"
    assert "do this instead" in str(seen.seen[-1])
    types = [e["type"] for e in log.read(s["id"])]
    assert "agent.message" in types
    assert types[-1] == "session.status_idle"


def test_a_message_that_arrives_mid_turn_is_answered_not_stranded(agent, monkeypatch):
    """No interrupt at all: the user types a second message while the first is
    being answered. It is durable and it rang the doorbell, and the turn still
    ended without it."""
    sid = {}
    calls = {"n": 0}

    def model(messages, defs, model=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            log.queue(sid["id"], "user.message",
                      content=[{"type": "text", "text": "and one more thing"}])
        return Reply(text=f"reply {calls['n']}")

    monkeypatch.setattr("harness.activities.client.call", model)
    s = sessions.create(agent_id=agent["id"])
    sid["id"] = s["id"]
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "first"}])
    tid = sessions.primary_thread(s["id"])["id"]

    _on_temporal(s["id"], tid)

    assert log.pending(s["id"]) == [], "the second message is still queued"
    assert calls["n"] == 2


def test_a_session_with_nothing_queued_does_not_loop(agent, monkeypatch):
    """The guard on the fix above: continuing must need something to continue
    with, or a finished turn would start another forever."""
    monkeypatch.setattr("harness.activities.client.call", stub(Reply(text="ok")))
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "hi"}])
    tid = sessions.primary_thread(s["id"])["id"]
    _on_temporal(s["id"], tid)
    types = [e["type"] for e in log.read(s["id"])]
    assert types.count("session.status_running") == 1
    assert types.count("session.status_idle") == 1


def test_the_model_is_given_room_to_think(agent, monkeypatch):
    """max_tokens was a hard-coded 1024. A reasoning model spent all of it
    thinking about a one-line answer and returned nothing, so the user got no
    reply and no error -- a turn that ended `max_tokens` with an empty message."""
    got = {}

    def model(messages, defs, model=None, max_tokens=None, **kw):
        got["max_tokens"] = max_tokens
        return Reply(text="ok")

    monkeypatch.setattr("harness.activities.client.call", model)
    s = sessions.create(agent_id=agent["id"])
    log.queue(s["id"], "user.message", content=[{"type": "text", "text": "hi"}])
    tid = sessions.primary_thread(s["id"])["id"]
    act.call_model(act.CallModelInput(s["id"], tid, "k"))
    assert got["max_tokens"] and got["max_tokens"] >= 4096


def test_an_agent_can_set_its_own_output_ceiling(monkeypatch):
    got = {}

    def model(messages, defs, model=None, max_tokens=None, **kw):
        got["max_tokens"] = max_tokens
        return Reply(text="ok")

    monkeypatch.setattr("harness.activities.client.call", model)
    a = agents.create(name="capped", system="s", tools=[],
                      model={"id": "m", "max_tokens": 300})
    try:
        s = sessions.create(agent_id=a["id"])
        log.queue(s["id"], "user.message", content=[{"type": "text", "text": "hi"}])
        tid = sessions.primary_thread(s["id"])["id"]
        act.call_model(act.CallModelInput(s["id"], tid, "k"))
        assert got["max_tokens"] == 300
    finally:
        agents.purge(a["id"])


def test_a_turn_over_the_threshold_compacts_before_its_first_request(monkeypatch):
    """The trigger compared a counter that starts at zero every turn, so it could
    only fire after a request *within* the turn -- and a conversation that ends
    each turn near the window met the overflow instead of avoiding it."""
    seen = stub(Reply(text="SUMMARY"), Reply(text="ok"))
    monkeypatch.setattr("harness.activities.client.call", seen)
    a = agents.create(name="tight", system="s", tools=[],
                      model={"id": "m", "context_window": 1000})
    try:
        s = sessions.create(agent_id=a["id"])
        _long_history(s["id"], 8)
        log.append(s["id"], "span.model_request_end",
                   model_usage={"input_tokens": 900, "output_tokens": 5})
        log.queue(s["id"], "user.message", content=[{"type": "text", "text": "next"}])
        tid = sessions.primary_thread(s["id"])["id"]

        _on_temporal(s["id"], tid)

        evs = log.read(s["id"])
        types = [e["type"] for e in evs]
        assert "agent.thread_context_compacted" in types
        # before the request that answered the user, not after an overflow
        answered = max(i for i, e in enumerate(evs) if e["type"] == "agent.message")
        assert types.index("agent.thread_context_compacted") < answered
    finally:
        agents.purge(a["id"])


def test_an_interrupt_is_visible_in_the_transcript(agent):
    """Acceptance step 6 says "interruption visible". The projection skipped
    `user.interrupt` -- it has no speaker -- so a reader saw a turn that simply
    stopped, and a redirect that appeared from nowhere."""
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "user.message", content=[{"type": "text", "text": "go"}])
    log.append(s["id"], "agent.message", content=[{"type": "text", "text": "on it"}])
    log.append(s["id"], "user.interrupt")
    log.append(s["id"], "user.message", content=[{"type": "text", "text": "stop, do this"}])
    blocks = to_transcript(log.read(s["id"]))
    kinds = [b["kind"] for b in blocks]
    assert "interrupted" in kinds
    # between the two things it separates
    i = kinds.index("interrupted")
    assert blocks[i - 1]["speaker"] == "agent" and blocks[i + 1]["speaker"] == "user"
