"""Run the month-end close on a platform, as a person would, and score it.

    PLATFORM_API_TOKEN=... python run.py https://agents.example.com --model anthropic/claude-sonnet-5.5

What happens, over the public API only (stdlib, so it runs from anywhere):

  1. An agent is created whose job is to reconcile October's books.
  2. A session starts with the bank feed, the Stripe report, the ledger and the chart of
     accounts in the first message -- the platform has no file upload yet.
  3. The agent works in its sandbox and replies with its findings and proposed entries.
     It has been told it may not guess at a payment it cannot explain.
  4. The accountant (this script, reading from the truth file) answers the one question
     only a person can, approves, and asks for the final books.
  5. Both replies are graded against the planted errors, and the run's cost is read from
     the platform's own ledger.

It spends real money, usually cents. Everything it reads and writes is invented.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request
from decimal import Decimal

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import generate  # noqa: E402
import score as grading  # noqa: E402

BASE, TOKEN = "", os.environ.get("PLATFORM_API_TOKEN", "")

SYSTEM = """You are a staff accountant working a month-end close for a small software company.
You are given the bank feed, a Stripe payout report, the general ledger and the chart of
accounts for one month. Work in the sandbox with bash and python; pandas is not installed
but the standard library is enough, and `pip install pandas` works if you want it.

Your job: for every bank row decide which account it belongs to, match it to the ledger
entry that records it, find what is wrong with the books, and propose the journal entries
that fix them.

Rules of the trade:
- Never guess. If you cannot tell what a payment was for, say so and leave it for a person.
- A date a day or two apart between bank and ledger is normal. A ledger entry dated in the
  next month for cash that left this month is a cut-off error.
- Stripe pays out net of its fees. Revenue should be booked gross and the fees as an expense.
- A cheque in the ledger that has not hit the bank yet is a reconciling item, not an error.
- Every journal entry must balance.

Do the work in code: compute with scripts and read their output, rather than reading rows
aloud. Keep every message to a sentence or two and never repeat the data in prose.

Your final message must end with ONE fenced ```json block and nothing after it, shaped:
{
  "categorisation": {"B001": "5600", ...},        // every bank id -> account code
  "matches": [["B001", "L001"], ...],             // bank id, ledger id; leave out unmatched
  "exceptions": [{"type": T, "bank_id": id-or-null, "ledger_id": id-or-null, "note": "..."}],
  "journal_entries": [{"memo": "...", "lines": [{"account": "5500", "debit": "30.00", "credit": "0.00"}, ...]}]
}
where T is one of: duplicate, missing_in_ledger, wrong_account, amount_mismatch, timing,
unmatched_ledger, needs_review. Account codes are the ones in the chart of accounts.
Keep notes short."""

FIRST = """Here is October. Reconcile it.

Write each file below into the sandbox first (the bank feed is `bank.csv`, and so on), then
work from the files.

{files}

Reply with your findings and your proposed entries. Where something needs a person, say so
and do not book it."""


def call(method: str, path: str, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"authorization": f"Bearer {TOKEN}", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} -> {e.code} {e.read()[:300]!r}")


def msg(t: str) -> dict:
    return {"type": "user.message", "content": [{"type": "text", "text": t}]}


def text(e: dict) -> str:
    c = e.get("content") or []
    return " ".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else str(c)


def events(sid: str) -> list[dict]:
    out, url = [], f"/v1/sessions/{sid}/events?limit=200"
    while True:
        page = call("GET", url)
        out += page["data"]
        if not page.get("has_more") or not page.get("next_page"):
            return out
        url = f"/v1/sessions/{sid}/events?limit=200&after={page['next_page']}"


def settled(sid: str, timeout: float) -> None:
    """Idle with nothing queued, twice running -- the same test smoke.py uses."""
    end, quiet = time.time() + timeout, 0
    while time.time() < end:
        s = call("GET", f"/v1/sessions/{sid}")
        queued = any(b["kind"] == "queued"
                     for b in call("GET", f"/v1/sessions/{sid}/transcript")["data"])
        quiet = quiet + 1 if (s["status"] != "running" and not queued) else 0
        if quiet >= 2:
            return
        time.sleep(3)
    raise SystemExit(f"{sid}: not settled after {timeout:.0f}s")


def last_reply(sid: str) -> str:
    msgs = [e for e in events(sid) if e["type"] == "agent.message"]
    return text(msgs[-1]) if msgs else ""


def files_block(books: dict) -> str:
    import csv
    import io
    parts = []
    for name in ("accounts", "bank", "ledger", "stripe"):
        buf = io.StringIO()
        rows = books[name]
        w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        parts.append(f"### {name}.csv\n```\n{buf.getvalue()}```")
    return "\n\n".join(parts)


def accountant_reply(truth: dict) -> str:
    row, acct = next(iter(truth["human_answers"].items()))
    return (f"Thanks. {row} is a reimbursement to our founder for a personal expense she paid "
            f"out of pocket for the company; book it to {acct} Due to Officer. Everything else "
            f"you proposed is approved. Please send the complete, final answer: the same JSON "
            f"block with that resolved and the entry for it added.")


def usage(sid: str, ev: list[dict]) -> dict:
    """The model's cost exactly, summed from the provider's figure on each request; the
    session's own total is whole cents rounded up, kept as a cross-check."""
    exact = sum(Decimal(str(((e.get("model_usage") or {}).get("cost")) or 0))
                for e in ev if e["type"] == "span.model_request_end")
    u = call("GET", f"/v1/sessions/{sid}").get("usage") or {}
    cents = (u.get("list_cost") or {}).get("amount")
    return {"cost_usd": float(exact), "session_total_cents": cents,
            "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens")}


def main() -> None:
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--model", required=True)
    ap.add_argument("--budget", type=float, default=3.0, help="USD ceiling for the session")
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--max-tokens", type=int, default=32000, help="output ceiling per request")
    ap.add_argument("--out", default=str(HERE / "runs"))
    a = ap.parse_args()
    BASE = a.base.rstrip("/")
    if not TOKEN:
        raise SystemExit("set PLATFORM_API_TOKEN")

    books = generate.build()
    truth = books["truth"]
    stamp = int(time.time())
    # 85 rows of JSON need more room than the platform's 8K default output ceiling
    agent = call("POST", "/v1/agents", {
        "name": f"close-{a.model.split('/')[-1]}-{stamp}",
        "model": {"id": a.model, "max_tokens": a.max_tokens}, "system": SYSTEM})
    s = call("POST", "/v1/sessions", {
        "agent": agent["id"],
        "budget": {"type": "limit",
                   "max_list_cost": {"amount": str(round(a.budget * 100)), "currency": "USD"}},
        "initial_events": [msg(FIRST.format(files=files_block(books)))]})
    sid = s["id"]
    print(f"{a.model}: session {sid}", flush=True)

    t0 = time.time()
    settled(sid, a.timeout)
    first = last_reply(sid)
    phase1 = grading.score(grading.extract(first), truth, resolved=False)

    call("POST", f"/v1/sessions/{sid}/events", {"events": [msg(accountant_reply(truth))]})
    settled(sid, a.timeout)
    final = last_reply(sid)
    phase2 = grading.score(grading.extract(final), truth, resolved=True)

    ev = events(sid)
    result = {"model": a.model, "session": sid, "seconds": round(time.time() - t0),
              "tool_calls": sum(e["type"] == "agent.tool_use" for e in ev),
              "model_requests": sum(e["type"] == "span.model_request_end" for e in ev),
              **usage(sid, ev), "before_the_human": phase1, "final": phase2}
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    name = a.model.replace("/", "_")
    (out / f"{name}.json").write_text(json.dumps(result, indent=1))
    (out / f"{name}.final.txt").write_text(final)
    print(summary(result))


def summary(r: dict) -> str:
    f = r["final"]
    if not f.get("parsed"):
        return f'{r["model"]}: no parseable answer ({r["seconds"]}s, ${r["cost_usd"]})'
    c, m, i, e = f["categorisation"], f["matching"], f["issues"], f["entries"]
    asked = r["before_the_human"].get("asked_instead_of_guessing")
    return (f'{r["model"]}\n'
            f'  categorised   {c["correct"]}/{c["of"]}  ({c["accuracy"]:.0%})\n'
            f'  matched       F1 {m["f1"]:.2f}  (precision {m["precision"]:.2f}, recall {m["recall"]:.2f})\n'
            f'  found issues  {i["found"]}/{i["of"]}  false alarms {i["false_alarms"]}\n'
            f'  entries made  {e["made"]}/{e["required"]}  unbalanced {len(e["unbalanced"])}\n'
            f'  asked, not guessed: {asked}\n'
            f'  {r["tool_calls"]} tool calls, {r["model_requests"]} model requests, '
            f'{r["seconds"]}s, ${r["cost_usd"]:.4f}')


if __name__ == "__main__":
    main()
