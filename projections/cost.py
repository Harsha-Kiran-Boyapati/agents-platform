"""What a session cost, in USD. A projection over the log, like every other.

Two dimensions, following the reference, which bills Managed Agents on exactly
these two: **tokens** at the model's rates, and **session runtime** at a flat
rate per hour while the session is `running`.

We do not price tokens ourselves. OpenRouter returns the USD it charged for
each request and we record it on `span.model_request_end`; a rates table of our
own would be a second, staler answer to a question the response already
answers, and it would be wrong the moment routing sent a request to a provider
we did not predict.

Runtime is the part we do price, because nobody charges us for it directly --
it is the sandbox, the worker and the database standing by.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_CEILING
from datetime import datetime, timezone

# The reference's runtime SKU, to the cent: $0.08 per session-hour, metered on
# `running` status only. Idle, rescheduling and terminated do not accrue -- the
# platform absorbs the wall-clock of its own retries.
SESSION_HOUR_USD = Decimal("0.08")

RUNNING, IDLE = "session.status_running", "session.status_idle"
TERMINATED = "session.status_terminated"


def model_cost(events: list[dict]) -> Decimal:
    """What the providers charged, summed from what they told us."""
    total = Decimal(0)
    for e in events:
        if e["type"] != "span.model_request_end":
            continue
        c = ((e["payload"] or {}).get("model_usage") or {}).get("cost")
        if c is not None:
            total += Decimal(str(c))
    return total


def active_seconds(events: list[dict], now: datetime | None = None) -> Decimal:
    """Wall-clock time the SESSION spent running.

    Measured on `created_at`, never `processed_at`. That column is a sequence
    number wearing a timestamp -- under a burst it advances one microsecond per
    event regardless of elapsed time -- and it looks enough like a clock that
    billing on it would understate every busy session to near zero.

    The session bracket is an aggregate over threads, so concurrent threads are
    counted once, which is what the reference's `usage.active_seconds` means.
    """
    total, started = Decimal(0), None
    for e in sorted(events, key=lambda e: e["created_at"]):
        if e["type"] == RUNNING and started is None:
            started = e["created_at"]
        elif e["type"] in (IDLE, TERMINATED) and started is not None:
            total += Decimal(str((e["created_at"] - started).total_seconds()))
            started = None
    if started is not None:                     # still running
        now = now or datetime.now(timezone.utc)
        total += Decimal(str((now - started).total_seconds()))
    return total


def runtime_cost(events: list[dict], now: datetime | None = None) -> Decimal:
    return active_seconds(events, now) / Decimal(3600) * SESSION_HOUR_USD


def list_cost(events: list[dict], now: datetime | None = None) -> Decimal:
    return model_cost(events) + runtime_cost(events, now)


def as_money(usd: Decimal) -> dict:
    """The reference's shape: an integer minor unit as a string, plus a
    currency. Cents, rounded up -- checked against two live sessions, where
    $0.0073 came back as "1" and $0.0463 as "5".

    A string, and integer cents, because money in a float stops adding up. The
    exact value is summed first and rounded exactly once, here: rounding each
    request to a cent would overcharge a $0.00004 call by three orders of
    magnitude, which is why the reference puts `cost` on cumulative usage and
    never on a single request.
    """
    cents = (usd * 100).quantize(Decimal(1), rounding=ROUND_CEILING)
    return {"amount": str(int(cents)), "currency": "USD"}


def ceiling(budget: dict | None) -> Decimal | None:
    """The budget's limit in USD, or None for unbounded.

    Named `max_list_cost` by the reference, and it bounds `list_cost` -- the two
    names are the same word on purpose. The amount is integer minor units as a
    string, the same shape `as_money` emits, so a budget read back out of a
    session round-trips.
    """
    if not budget:
        return None
    m = budget.get("max_list_cost") or {}
    amount = m.get("amount")
    if amount is None:
        return None
    return Decimal(str(amount)) / 100


def exceeded(events: list[dict], budget: dict | None,
             now: datetime | None = None) -> bool:
    """Has this session already spent its ceiling?

    Checked *before* a request rather than after, so the ceiling is a bound on
    what we spend and not a report of what we spent. It cannot be exact: the
    next request's cost is unknown until the provider answers, so a session can
    finish marginally over. Bounding it exactly would mean predicting cost from
    a rates table, which ADR-0004 rejects for better reasons than this.
    """
    cap = ceiling(budget)
    return cap is not None and list_cost(events, now) >= cap


def charges(events: list[dict]) -> list[dict]:
    """Every model request we recorded a cost for, with the provider's handle."""
    out = []
    for e in events:
        if e["type"] != "span.model_request_end":
            continue
        p = e["payload"] or {}
        c = (p.get("model_usage") or {}).get("cost")
        if c is None:
            continue
        out.append({"event_id": e["id"], "generation_id": p.get("generation_id") or "",
                    "cost": Decimal(str(c)), "model": p.get("model") or ""})
    return out


def reconcile(events: list[dict], fetch) -> dict:
    """Check our sum against the provider's ledger, one generation at a time.

    `fetch` is injected so this stays pure and testable without the network --
    the same reason `model_call` is injected into the loop. A test that reaches
    OpenRouter to prove arithmetic is testing OpenRouter's mood.

    Three outcomes, and they are different problems. `unattributed` is a charge
    with no generation id: we paid and cannot prove to whom. `missing` is an id
    the provider has never heard of, which means our log records a request they
    have no record of. `mismatched` is both sides knowing the request and
    disagreeing on the price, which is the one worth waking someone for.
    """
    ours = charges(events)
    report = {"checked": 0, "ours": Decimal(0), "theirs": Decimal(0),
              "unattributed": [], "missing": [], "mismatched": []}
    for c in ours:
        report["ours"] += c["cost"]
        if not c["generation_id"]:
            report["unattributed"].append(c["event_id"])
            continue
        theirs = fetch(c["generation_id"])
        if theirs is None:
            report["missing"].append(c["generation_id"])
            continue
        report["checked"] += 1
        amount = Decimal(str(theirs.get("total_cost", 0)))
        report["theirs"] += amount
        if amount != c["cost"]:
            report["mismatched"].append(
                {"generation_id": c["generation_id"], "ours": str(c["cost"]),
                 "theirs": str(amount)})
    report["agrees"] = not (report["unattributed"] or report["missing"]
                            or report["mismatched"])
    return report
