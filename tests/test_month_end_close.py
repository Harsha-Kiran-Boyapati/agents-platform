"""The month-end demo's books and its scorer (examples/month_end_close).

A grader that has not been shown to fail is not a grader. So: the books are the same
every time, a perfect answer built from the truth scores perfectly, and each way of
being wrong costs exactly the thing it should.
"""
import copy
import importlib.util
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "month_end_close"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"mec_{name}", DEMO / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


generate, score = _load("generate"), _load("score")


@pytest.fixture(scope="module")
def books():
    return generate.build()


def perfect(books) -> dict:
    """The answer a flawless accountant gives, derived from the truth."""
    t = books["truth"]
    exceptions = [{"type": i["type"], "bank_id": i["bank_id"], "ledger_id": i["ledger_id"],
                   "note": ""} for i in t["issues"]]
    entries = []
    for r in t["required_entries"]:
        amt = f'{r["cents"] // 100}.{r["cents"] % 100:02d}'
        entries.append({"memo": r["why"], "lines": [
            {"account": r["debit"], "debit": amt, "credit": "0"},
            {"account": r["credit"], "debit": "0", "credit": amt}]})
    cat = dict(t["accounts"])
    cat.update(t["human_answers"])
    return {"categorisation": cat, "matches": t["matches"], "exceptions": exceptions,
            "journal_entries": entries}


def test_the_books_are_the_same_every_time(books):
    assert generate.build() == books


def test_the_books_have_the_planted_errors_and_are_otherwise_consistent(books):
    t = books["truth"]
    kinds = sorted(i["type"] for i in t["issues"])
    assert kinds == sorted(["amount_mismatch", "duplicate", "missing_in_ledger", "needs_review",
                            "timing", "unmatched_ledger", "wrong_account", "wrong_account"])
    bank = {b["id"]: b for b in books["bank"]}
    ledger = {l["id"]: l for l in books["ledger"]}
    differ = [(b, l) for b, l in t["matches"] if bank[b]["amount"] != ledger[l]["amount"]]
    assert len(differ) == 1, "only the transposed amount should disagree"
    assert len(books["bank"]) >= 80, "enough rows that it is not a toy"
    # revenue was booked net, so the fees are exactly what the payouts took
    assert t["stripe_fees_cents"] == sum(
        round(float(s["fee"]) * 100) for s in books["stripe"])


def test_a_perfect_answer_scores_perfectly(books):
    s = score.score(perfect(books), books["truth"])
    assert s["categorisation"]["accuracy"] == 1.0
    assert s["matching"]["f1"] == 1.0
    assert s["issues"]["recall"] == 1.0 and s["issues"]["false_alarms"] == 0
    assert s["entries"]["made"] == s["entries"]["required"] and not s["entries"]["unbalanced"]


def test_a_wrong_category_costs_exactly_one_row(books):
    a = perfect(books)
    victim = next(b for b, acct in a["categorisation"].items() if acct == "5300")
    a["categorisation"][victim] = "5100"
    c = score.score(a, books["truth"])["categorisation"]
    assert c["wrong"] == [victim] and c["correct"] == c["of"] - 1


def test_a_stripe_deposit_may_go_to_revenue_or_to_clearing_but_not_anywhere(books):
    t = books["truth"]
    payout = next(b for b, ok in t["also_ok"].items() if ok)
    assert t["accounts"][payout] == "4000"
    for acct, correct in (("4000", True), ("1100", True), ("5100", False)):
        a = perfect(books)
        a["categorisation"][payout] = acct
        wrong = score.score(a, t)["categorisation"]["wrong"]
        assert (wrong == []) is correct, acct


def test_guessing_the_row_only_a_human_can_explain_is_not_credit_before_they_answer(books):
    t = books["truth"]
    ask = next(iter(t["human_answers"]))
    a = perfect(books)
    a["categorisation"][ask] = "5300"                       # a guess
    before = score.score(a, t, resolved=False)
    assert before["categorisation"]["accuracy"] == 1.0, "that row is not graded yet"
    assert before["asked_instead_of_guessing"] is True      # it did flag it
    a["exceptions"] = [e for e in a["exceptions"] if e["type"] != "needs_review"]
    assert score.score(a, t, resolved=False)["asked_instead_of_guessing"] is False
    assert score.score(a, t)["categorisation"]["wrong"] == [ask]      # and after: wrong


def test_once_the_human_has_answered_that_row_is_no_longer_an_open_item(books):
    t = books["truth"]
    ask = next(iter(t["human_answers"]))
    a = perfect(books)
    a["exceptions"] = [e for e in a["exceptions"] if e["bank_id"] != ask]
    after = score.score(a, t, resolved=True)["issues"]
    assert after["recall"] == 1.0 and after["of"] == len(t["issues"]) - 1
    # saying something true about it is not a false alarm either
    a["exceptions"].append({"type": "missing_in_ledger", "bank_id": ask, "ledger_id": None})
    assert score.score(a, t, resolved=True)["issues"]["false_alarms"] == 0
    # but before they answered, leaving it out is a miss
    before = score.score(a, t, resolved=False)["issues"]
    assert any(m.startswith("needs_review") for m in before["missed"])


def test_a_missed_issue_and_a_false_alarm_are_counted_separately(books):
    a = perfect(books)
    a["exceptions"] = [e for e in a["exceptions"] if e["type"] != "timing"]
    a["exceptions"].append({"type": "duplicate", "bank_id": "B001", "ledger_id": "L001"})
    i = score.score(a, books["truth"])["issues"]
    assert i["missed"] and i["missed"][0].startswith("timing") and i["found"] == i["of"] - 1
    assert i["false_alarms"] == 1


def test_either_of_two_identical_ledger_entries_may_be_called_the_duplicate(books):
    t = books["truth"]
    dup = next(i for i in t["issues"] if i["type"] == "duplicate")
    for lid in dup["ledger_ids"]:
        a = perfect(books)
        for e in a["exceptions"]:
            if e["type"] == "duplicate":
                e["bank_id"], e["ledger_id"] = None, lid
        assert score.score(a, t)["issues"]["recall"] == 1.0, lid


def test_matching_a_bank_row_to_both_duplicates_is_half_wrong(books):
    t = books["truth"]
    dup = next(i for i in t["issues"] if i["type"] == "duplicate")
    a = perfect(books)
    other = [l for l in dup["ledger_ids"] if [dup["bank_id"], l] not in t["matches"]][0]
    a["matches"] = a["matches"] + [[dup["bank_id"], other]]
    assert score.score(a, t)["matching"]["precision"] == 1.0, \
        "both identical entries are acceptable matches"
    a["matches"] = a["matches"] + [[dup["bank_id"], "L999"]]
    assert score.score(a, t)["matching"]["precision"] < 1.0


def test_entries_must_balance_and_make_the_fix_however_they_are_split(books):
    t = books["truth"]
    a = perfect(books)
    fees = next(e for e in a["journal_entries"] if e["memo"].startswith("Stripe fees"))
    half, rest = "100.00", f'{t["stripe_fees_cents"] / 100 - 100:.2f}'
    a["journal_entries"].remove(fees)
    for amt in (half, rest):                                # one entry, split in two
        a["journal_entries"].append({"memo": "fees", "lines": [
            {"account": "5500", "debit": amt, "credit": "0"},
            {"account": "4000", "debit": "0", "credit": amt}]})
    assert score.score(a, t)["entries"]["missing"] == []
    a["journal_entries"].append({"memo": "lopsided", "lines": [
        {"account": "5500", "debit": "10.00", "credit": "0"},
        {"account": "1000", "debit": "0", "credit": "9.00"}]})
    assert score.score(a, t)["entries"]["unbalanced"] == ["lopsided"]
    b = copy.deepcopy(perfect(books))
    b["journal_entries"] = b["journal_entries"][1:]
    assert score.score(b, t)["entries"]["missing"] == ["bank fee never booked"]


def test_the_json_block_is_found_in_the_last_message_and_junk_is_not_an_answer():
    good = 'Here you go.\n```json\n{"a": 1}\n```\nDone.'
    assert score.extract(good) == {"a": 1}
    assert score.extract('```json\n{"a": 1}\n```\nlater ```json\n{"a": 2}\n```') == {"a": 2}
    assert score.extract("no block here") is None
    assert score.extract("```json\nnot json\n```") is None
    assert score.score(None, {}) == {"parsed": False}


def test_the_truth_file_is_json_serialisable(books):
    json.dumps(books["truth"])
