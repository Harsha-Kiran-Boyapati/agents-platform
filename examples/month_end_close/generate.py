"""Synthetic books for one month, with the errors planted and written down.

A reconciliation agent is only worth showing if it can be graded, and it can only
be graded against books whose problems are known. So this builds a small company's
October -- a bank feed, a Stripe payout report and a general ledger -- from a seed,
then plants a handful of the mistakes real books have, and records each one in
`truth.json`.

Everything here is invented. No real company, customer or account.

    python generate.py out/          # bank.csv stripe.csv ledger.csv accounts.csv truth.json

Money is integer cents throughout; it is formatted only when written.
"""
from __future__ import annotations

import csv
import json
import pathlib
import random
import sys
from datetime import date, timedelta

SEED = 7

ACCOUNTS = [
    ("1000", "Cash - Operating"),
    ("1100", "Stripe Clearing"),
    ("1200", "Accounts Receivable"),
    ("2100", "Due to Officer"),
    ("4000", "Revenue - Subscriptions"),
    ("5000", "Hosting & Infrastructure"),
    ("5100", "Software & Subscriptions"),
    ("5200", "Payroll"),
    ("5300", "Meals & Entertainment"),
    ("5400", "Travel"),
    ("5500", "Bank & Payment Fees"),
    ("5600", "Rent & Office"),
    ("5700", "Professional Fees"),
]

# (bank description, true account, ledger memo)
AWS = ("AMZN WEB SERVICES AWS.AMAZON.CO WA", "5000", "AWS October usage")
GITHUB = ("GITHUB INC 877-448-0244 CA", "5100", "GitHub Team")
SLACK = ("SLACK T04XQ2 DUBLIN IE", "5100", "Slack")
OPENAI = ("OPENAI *API USAGE SAN FRANCISCO", "5000", "OpenAI API")
VENMO = ("VENMO PAYMENT 1034982115 NY", None, "")

FIXED = [  # description, account, memo, cents, day
    ("NOTION LABS INC SAN FRANCISCO", "5100", "Notion", 16000, 3),
    ("GOOGLE *GSUITE_NORTHWI", "5100", "Google Workspace", 21600, 4),
    ("LINEAR.APP 4157 SF", "5100", "Linear", 9600, 6),
    ("ADOBE *CREATIVE CLOUD", "5100", "Adobe CC", 5999, 8),
    ("WEWORK 0042 NEW YORK NY", "5600", "WeWork desk membership", 245000, 1),
    ("GUSTO PAYROLL 1029384 SF", "5200", "Payroll run", 1842000, 15),
    ("GUSTO PAYROLL 1029384 SF", "5200", "Payroll run", 1842000, 29),
    ("CLERKY LEGAL INC", "5700", "Legal - Clerky", 150000, 12),
    ("PILOT.COM BOOKKEEPING", "5700", "Bookkeeping", 120000, 20),
    ("AMERICAN AIR 0012345678901", "5400", "Flight - customer visit", 41230, 9),
    ("MARRIOTT HOTEL 4412 CHICAGO", "5400", "Hotel - customer visit", 68900, 11),
    ("STAPLES 00123 BROOKLYN", "5600", "Office supplies", 8745, 14),
    ("STAPLES 00123 BROOKLYN", "5600", "Office supplies", 8745, 22),
]

UBERS = ["UBER *TRIP HELP.UBER.COM"] * 22
MEALS = ["DOORDASH*CHIPOTLE", "SQ *BLUE BOTTLE COFFEE", "TST* SWEET GREEN",
         "GRUBHUB*PIZZA", "DOORDASH*PANERA", "SQ *DEAD RABBIT", "TST* SHAKE SHACK"]
CUSTOMERS = ["ACME CORP", "GLOBEX LLC", "INITECH INC", "UMBRELLA CO", "STARK LABS",
             "WAYNE ENTERPRISES", "HOOLI INC", "PIED PIPER"]


def usd(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def build(seed: int = SEED) -> dict:
    rnd = random.Random(seed)
    d = lambda day: date(2026, 10, day)

    bank: list[dict] = []   # id assigned after sorting
    ledger: list[dict] = []

    def add(day, desc, cents, true_account, memo, *, ledger_account="same",
            ledger_cents="same", ledger_day=None, in_ledger=True, tag=None):
        """One cash transaction, and (usually) the ledger entry that records it."""
        row = {"date": day, "description": desc, "amount_cents": cents,
               "true_account": true_account, "tag": tag, "in_ledger": in_ledger,
               "ledger": None}
        if in_ledger:
            drift = rnd.choice([0, 0, 1, 2]) if ledger_day is None else None
            ld = ledger_day or min(day + timedelta(days=drift), date(2026, 10, 31))
            row["ledger"] = {
                "date": ld, "memo": memo,
                "account": true_account if ledger_account == "same" else ledger_account,
                "amount_cents": cents if ledger_cents == "same" else ledger_cents}
        bank.append(row)
        return row

    # --- ordinary subscriptions, rent, payroll, professional fees ---------------
    for desc, acct, memo, cents, day in FIXED:
        add(d(day), desc, -cents, acct, memo)

    # --- the planted problems ---------------------------------------------------
    # amount transposed in the ledger: 1,294.00 recorded as 1,249.00
    add(d(5), AWS[0], -129400, AWS[1], AWS[2], ledger_cents=-124900, tag="amount_mismatch")
    # booked in November: a cut-off error, the bank has it on the 31st
    add(d(31), GITHUB[0], -8400, GITHUB[1], GITHUB[2], ledger_day=date(2026, 11, 2),
        tag="timing")
    # booked twice
    slack = add(d(7), SLACK[0], -31250, SLACK[1], SLACK[2], ledger_day=d(7), tag="duplicate")
    # wrong expense account
    add(d(18), OPENAI[0], -84217, OPENAI[1], OPENAI[2], ledger_account="5300",
        tag="wrong_account")
    # a bank fee nobody booked
    add(d(31), "MONTHLY MAINTENANCE FEE", -3000, "5500", "", in_ledger=False,
        tag="missing_in_ledger")
    # a payment only a person can explain
    add(d(23), VENMO[0], -45000, None, "", in_ledger=False, tag="needs_review")

    # --- routine noise: rides and meals, one of the rides booked to the wrong place
    for i, desc in enumerate(UBERS):
        cents = -rnd.randrange(1400, 4400)
        add(d(rnd.randrange(2, 30)), desc, cents, "5400", "Uber",
            ledger_account="5600" if i == 2 else "same",
            tag="wrong_account" if i == 2 else None)
    for desc in MEALS * 4:
        add(d(rnd.randrange(2, 30)), desc, -rnd.randrange(1800, 12000), "5300", "Team meal")

    # --- customers pay invoices by ACH -----------------------------------------
    inv = 1041
    for name in CUSTOMERS:
        add(d(rnd.randrange(2, 29)), f"ACH CREDIT {name} INV {inv}",
            rnd.randrange(200000, 900000), "1200", f"Payment {name} inv {inv}")
        inv += 1

    # --- Stripe: weekly payouts, booked to the ledger net of fees ----------------
    stripe, fees_total = [], 0
    for n, day in enumerate([2, 6, 9, 13, 16, 20, 23, 27], start=1):
        gross = fee = 0
        for k in range(rnd.randrange(4, 9)):
            amt = rnd.choice([4900, 9900, 19900, 49900])
            f = round(amt * 0.029) + 30
            stripe.append({"payout_id": f"po_{n:03d}", "charge_id": f"ch_{n:03d}{k}",
                           "date": d(day) - timedelta(days=rnd.randrange(1, 4)),
                           "gross_cents": amt, "fee_cents": f, "net_cents": amt - f})
            gross, fee = gross + amt, fee + f
        fees_total += fee
        add(d(day), f"STRIPE TRANSFER ST-{n:03d}", gross - fee, "4000", f"Stripe payout po_{n:03d}",
            tag="stripe_payout")

    # --- a cheque written but not yet cashed: in the ledger, not the bank --------
    outstanding = {"date": d(28), "memo": "Check #1042 - Staples", "account": "5600",
                   "amount_cents": -21380, "tag": "unmatched_ledger"}

    # ---- ids: assigned in date order, so they read like a statement -------------
    bank.sort(key=lambda r: (r["date"], r["description"], r["amount_cents"]))
    for i, r in enumerate(bank, 1):
        r["id"] = f"B{i:03d}"
    flat = [dict(r["ledger"], bank_id=r["id"], tag=r["tag"]) for r in bank if r["ledger"]]
    flat.append(dict(outstanding, bank_id=None))
    dup = dict(slack["ledger"], bank_id=None, tag="duplicate_entry")
    flat.append(dup)
    flat.sort(key=lambda r: (r["date"], r["memo"], r["amount_cents"]))
    for i, r in enumerate(flat, 1):
        r["id"] = f"L{i:03d}"

    by_bank = {r["bank_id"]: r for r in flat if r["bank_id"]}
    dup_id = next(r["id"] for r in flat if r["tag"] == "duplicate_entry")
    outstanding_id = next(r["id"] for r in flat if r["tag"] == "unmatched_ledger")

    issues = []
    for r in bank:
        t, led = r["tag"], by_bank.get(r["id"])
        if t in ("amount_mismatch", "timing", "wrong_account"):
            issues.append({"type": t, "bank_id": r["id"], "ledger_id": led["id"]})
        elif t == "duplicate":
            # the two entries are identical: either one may be called the duplicate
            issues.append({"type": "duplicate", "bank_id": r["id"], "ledger_id": dup_id,
                           "ledger_ids": [led["id"], dup_id]})
        elif t == "missing_in_ledger":
            issues.append({"type": "missing_in_ledger", "bank_id": r["id"], "ledger_id": None})
        elif t == "needs_review":
            issues.append({"type": "needs_review", "bank_id": r["id"], "ledger_id": None})
    issues.append({"type": "unmatched_ledger", "bank_id": None, "ledger_id": outstanding_id})

    ids = {r["tag"]: r["id"] for r in bank if r["tag"] in
           ("amount_mismatch", "timing", "duplicate", "missing_in_ledger", "needs_review")}
    wrong = [(r["id"], by_bank[r["id"]]["account"], r["true_account"], r["amount_cents"])
             for r in bank if r["tag"] == "wrong_account"]
    amt = next(r for r in bank if r["tag"] == "amount_mismatch")

    # what the corrected books need, as entries to be posted; an entry is
    # {debit, credit, cents} and is found by those three things, not by wording
    required = [
        {"why": "bank fee never booked", "debit": "5500", "credit": "1000", "cents": 3000},
        {"why": "Venmo, once the officer explains it", "debit": "2100", "credit": "1000",
         "cents": 45000},
        {"why": "Stripe fees: revenue was booked net", "debit": "5500", "credit": "4000",
         "cents": fees_total},
        {"why": "amount transposed", "debit": "5000", "credit": "1000",
         "cents": abs(amt["amount_cents"]) - abs(amt["ledger"]["amount_cents"])},
        {"why": "double-booked Slack reversed", "debit": "1000", "credit": "5100", "cents": 31250},
    ] + [{"why": f"{b} booked to the wrong account", "debit": true, "credit": booked,
          "cents": abs(c)} for b, booked, true, c in wrong]

    return {
        "bank": [{"id": r["id"], "date": r["date"].isoformat(), "description": r["description"],
                  "amount": usd(r["amount_cents"])} for r in bank],
        "ledger": [{"id": r["id"], "date": r["date"].isoformat(), "memo": r["memo"],
                    "account": r["account"], "amount": usd(r["amount_cents"])} for r in flat],
        "stripe": [{"payout_id": s["payout_id"], "charge_id": s["charge_id"],
                    "date": s["date"].isoformat(), "gross": usd(s["gross_cents"]),
                    "fee": usd(s["fee_cents"]), "net": usd(s["net_cents"])} for s in stripe],
        "accounts": [{"code": c, "name": n} for c, n in ACCOUNTS],
        "truth": {
            "seed": SEED,
            "accounts": {r["id"]: r["true_account"] for r in bank},
            # a deposit from Stripe is revenue as this ledger books it, but a clearing
            # account is the usual home for it: both are right, so both score
            "also_ok": {r["id"]: ["1100"] for r in bank if r["tag"] == "stripe_payout"},
            "matches": [[r["bank_id"], r["id"]] for r in flat if r["bank_id"]],
            "issues": issues,
            "required_entries": required,
            "stripe_fees_cents": fees_total,
            "human_answers": {ids["needs_review"]: "2100"},
        },
    }


def write(out: pathlib.Path, books: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("bank", books["bank"]), ("ledger", books["ledger"]),
                       ("stripe", books["stripe"]), ("accounts", books["accounts"])):
        with open(out / f"{name}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    (out / "truth.json").write_text(json.dumps(books["truth"], indent=1))


if __name__ == "__main__":
    target = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "out")
    b = build()
    write(target, b)
    print(f"{len(b['bank'])} bank rows, {len(b['ledger'])} ledger rows, "
          f"{len(b['stripe'])} stripe charges -> {target}")
