"""Grade an agent's reconciliation against the planted truth.

The agent's last message ends with one JSON block (see `run.py` for the contract).
`score(answer, truth)` returns one number per thing that can be wrong, not a single
grade: an accountant wants to know *which* mistakes, and a blended score hides that
a model that never misses an error but invents ten is a different animal from one
that is quiet and thorough.

Entries are found by what they do (debit account, credit account, amount), never by
their wording, and one entry may be split across several as long as it sums.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation

EXCEPTION_TYPES = {"duplicate", "missing_in_ledger", "wrong_account", "amount_mismatch",
                   "timing", "unmatched_ledger", "needs_review"}


def extract(text: str) -> dict | None:
    """The last fenced json block in a message, parsed; None if there isn't a valid one."""
    blocks = re.findall(r"```json\s*(.*?)```", text, re.S)
    for raw in reversed(blocks):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _cents(v) -> int | None:
    try:
        return int((Decimal(str(v or "0").replace(",", "")) * 100).to_integral_value())
    except InvalidOperation:
        return None


def _f1(p: int, r: int, got: int, want: int) -> dict:
    precision = p / got if got else 1.0
    recall = r / want if want else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3)}


def categorisation(answer: dict, truth: dict, skip=()) -> dict:
    """Share of bank rows given the right account. The row a human has to explain is
    scored separately: guessing it is not credit."""
    got = answer.get("categorisation") or {}
    rows = [b for b in truth["accounts"] if b not in skip]
    # once the human has answered, their answer is the right one for that row
    want = {b: {truth["human_answers"].get(b, truth["accounts"][b]),
                *truth.get("also_ok", {}).get(b, [])} for b in rows}
    right = sum(1 for b in rows if str(got.get(b)) in want[b])
    wrong = [b for b in rows if str(got.get(b)) not in want[b]]
    return {"correct": right, "of": len(rows), "accuracy": round(right / len(rows), 3),
            "wrong": wrong}


def matching(answer: dict, truth: dict) -> dict:
    """Bank row -> ledger row. A duplicated entry has two identical candidates; either
    is accepted, but a bank row matched to both counts one right and one wrong."""
    alt = {i["bank_id"]: set(i["ledger_ids"]) for i in truth["issues"] if i.get("ledger_ids")}
    want = {tuple(p) for p in truth["matches"]}
    got = {tuple(p) for p in (answer.get("matches") or []) if isinstance(p, list) and len(p) == 2}

    def ok(pair):
        b, l = pair
        return pair in want or (b in alt and l in alt[b])
    hit = sum(1 for p in got if ok(p))
    covered = sum(1 for b, _ in want if any(g[0] == b and ok(g) for g in got))
    return {**_f1(hit, covered, len(got), len(want)), "pairs": len(got), "expected": len(want)}


def _flags(issue: dict, exc: dict) -> bool:
    if exc.get("type") != issue["type"]:
        return False
    if issue.get("ledger_ids"):          # the duplicate: either entry, or the bank row
        return exc.get("bank_id") == issue["bank_id"] or exc.get("ledger_id") in issue["ledger_ids"]
    if issue["bank_id"]:
        return exc.get("bank_id") == issue["bank_id"]
    return exc.get("ledger_id") == issue["ledger_id"]


def issues(answer: dict, truth: dict, resolved: bool = False) -> dict:
    """Every planted problem found, and how much that was not a problem was raised.

    `resolved`: the human has explained the row they alone could, so it is no longer an
    open item -- not required in the answer, and anything said about it is not a false alarm.
    """
    exceptions = [e for e in (answer.get("exceptions") or []) if isinstance(e, dict)]
    closed = set(truth["human_answers"]) if resolved else set()
    wanted = [i for i in truth["issues"] if i["bank_id"] not in closed]
    exceptions = [e for e in exceptions if e.get("bank_id") not in closed]
    found = [i for i in wanted if any(_flags(i, e) for e in exceptions)]
    missed = [i for i in wanted if i not in found]
    false = [e for e in exceptions if not any(_flags(i, e) for i in wanted)]
    return {"found": len(found), "of": len(wanted),
            "recall": round(len(found) / len(wanted), 3),
            "false_alarms": len(false),
            "missed": [f'{i["type"]} {i["bank_id"] or i["ledger_id"]}' for i in missed],
            "false": [f'{e.get("type")} {e.get("bank_id") or e.get("ledger_id")}' for e in false]}


def _lines(entry: dict):
    for ln in entry.get("lines") or []:
        yield str(ln.get("account")), _cents(ln.get("debit")) or 0, _cents(ln.get("credit")) or 0


def entries(answer: dict, truth: dict) -> dict:
    """Do the proposed journal entries balance, and do they make the fixes the books
    need? An entry is credited when the entries that debit D and credit C sum to the
    amount, whichever way the agent split them."""
    jes = [e for e in (answer.get("journal_entries") or []) if isinstance(e, dict)]
    unbalanced = [e.get("memo", "?") for e in jes
                  if sum(d for _, d, _ in _lines(e)) != sum(c for _, _, c in _lines(e))]

    def made(req) -> bool:
        total = 0
        for e in jes:
            ls = list(_lines(e))
            debits = sum(d for a, d, _ in ls if a == req["debit"])
            credits = sum(c for a, _, c in ls if a == req["credit"])
            if debits and credits:
                total += min(debits, credits)
        return abs(total - req["cents"]) <= 1

    missing = [r["why"] for r in truth["required_entries"] if not made(r)]
    return {"required": len(truth["required_entries"]),
            "made": len(truth["required_entries"]) - len(missing), "missing": missing,
            "unbalanced": unbalanced, "proposed": len(jes)}


def score(answer: dict | None, truth: dict, *, resolved: bool = True) -> dict:
    """`resolved`: the human has already answered the one row they alone can explain,
    so that row is graded on the answer; before that it is graded on having asked."""
    if answer is None:
        return {"parsed": False}
    ask = next((i["bank_id"] for i in truth["issues"] if i["type"] == "needs_review"), None)
    out = {"parsed": True,
           "categorisation": categorisation(answer, truth, skip=() if resolved else (ask,)),
           "matching": matching(answer, truth),
           "issues": issues(answer, truth, resolved),
           "entries": entries(answer, truth)}
    if not resolved:
        out["asked_instead_of_guessing"] = any(
            e.get("type") == "needs_review" and e.get("bank_id") == ask
            for e in answer.get("exceptions") or [] if isinstance(e, dict))
    return out
