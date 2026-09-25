"""Acceptance step 7: our cost sum reconciles against the provider's ledger.

"Our arithmetic is right" is a weaker claim than it sounds — it checks we can
add up numbers we wrote down ourselves. This checks them against the party that
sends the invoice.
"""
import os
import sys
from decimal import Decimal

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from harness import client                                 # noqa: E402
from harness.client import Reply                           # noqa: E402
from projections import cost                               # noqa: E402
from store import agents, db, events as log, sessions       # noqa: E402

LIVE = pytest.mark.live
NEEDS_KEY = pytest.mark.skipif(not os.environ.get("OPENROUTER_API_KEY"),
                               reason="needs OPENROUTER_API_KEY")


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.setup()


@pytest.fixture
def agent():
    a = agents.create(name="recon", system="Terse. Use bash.", tools=[])
    yield a
    agents.purge(a["id"])


def _charge(gen_id, amount):
    return {"id": f"e-{gen_id}", "type": "span.model_request_end",
            "payload": {"generation_id": gen_id, "model": "m",
                        "model_usage": {"cost": amount}}}


# ---- the logic, offline
def test_every_charge_carries_a_generation_id(agent):
    """The claim underneath reconciliation. A cost with no id is money we spent
    and cannot attribute."""
    s = sessions.create(agent_id=agent["id"])
    log.append(s["id"], "span.model_request_end", generation_id="gen-abc",
               model_usage={"cost": "0.0004", "input_tokens": 9})
    found = cost.charges(log.read(s["id"]))
    assert len(found) == 1
    assert found[0]["generation_id"] == "gen-abc"
    assert found[0]["cost"] == Decimal("0.0004")


def test_agreement_is_reported_when_both_sides_match():
    report = cost.reconcile([_charge("gen-1", "0.01"), _charge("gen-2", "0.02")],
                            lambda g: {"total_cost": 0.01 if g == "gen-1" else 0.02})
    assert report["agrees"] and report["checked"] == 2
    assert report["ours"] == report["theirs"] == Decimal("0.03")


def test_the_three_disagreements_are_kept_apart():
    """They are different problems. Unattributed: we paid and cannot say to whom.
    Missing: we recorded a request they have no record of. Mismatched: both sides
    know it and disagree on the price -- the one worth waking someone for."""
    unattributed = {"id": "e-x", "type": "span.model_request_end",
                    "payload": {"model_usage": {"cost": "0.05"}}}
    report = cost.reconcile(
        [_charge("gen-ok", "0.01"), _charge("gen-gone", "0.02"),
         _charge("gen-differs", "0.03"), unattributed],
        lambda g: {"total_cost": 0.01} if g == "gen-ok"
        else None if g == "gen-gone" else {"total_cost": 0.99})
    assert report["missing"] == ["gen-gone"]
    assert report["unattributed"] == ["e-x"]
    assert report["mismatched"] == [{"generation_id": "gen-differs",
                                     "ours": "0.03", "theirs": "0.99"}]
    assert not report["agrees"]


def test_a_session_with_no_model_requests_trivially_agrees():
    assert cost.reconcile([], lambda g: None)["agrees"] is True


# ---- against the real provider
@LIVE
@NEEDS_KEY
def test_an_unknown_generation_is_missing_not_an_error():
    """A 404 is a finding, not a failure: a charge against a generation the
    provider never heard of is the discrepancy this exists to surface."""
    assert client.generation("gen-definitely-not-real") is None


@LIVE
@NEEDS_KEY
def test_a_real_turns_cost_reconciles_to_the_cent(agent):
    """Acceptance step 7, end to end. One real request, then ask OpenRouter what
    they charged for it."""
    s = sessions.create(agent_id=agent["id"])
    # blocks, not a bare string: every message reaching the client comes from
    # `to_messages`, which always produces content blocks
    reply = client.call([{"role": "user",
                          "content": [{"type": "text",
                                       "text": "Say OK and nothing else."}]}],
                        [], model=agent["model"]["id"])
    assert reply.generation_id, "no generation id came back; reconciliation is blind"
    log.append(s["id"], "span.model_request_end", generation_id=reply.generation_id,
               model=reply.model, model_usage=dict(reply.usage))

    # Their ledger is eventually consistent -- measured at six to ten seconds
    # behind the response. A fixed sleep against that is flaky by construction,
    # so poll, and let it fail honestly if it never settles.
    def settled(generation_id, deadline=40.0):
        import time
        waited = 0.0
        while waited < deadline:
            found = client.generation(generation_id)
            if found is not None:
                return found
            time.sleep(2)
            waited += 2
        return None

    report = cost.reconcile(log.read(s["id"]), settled)

    assert report["missing"] == [] and report["unattributed"] == []
    assert report["checked"] == 1
    assert report["mismatched"] == [], report["mismatched"]
    assert report["ours"] > 0
