# 06-platform — what a session costs

Two dimensions, following the reference, which bills Managed Agents on
exactly these two:

| dimension | rate | metered on |
|---|---|---|
| tokens | whatever the provider charged | `span.model_request_end.model_usage.cost` |
| session runtime | **$0.08 per session-hour** | `running` status duration |

## We do not price tokens

OpenRouter returns the exact USD it charged for each request:

```json
"usage": {"prompt_tokens": 9, "completion_tokens": 32, "cost": 7.3e-06,
          "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0}},
"provider": "Meta",
"id": "gen-1790283754-nlJDHLWDTNNliq7ulzeh"
```

So there is no rates table. One would be a second, staler answer to a
question the response already answers — wrong after any provider price
change, and wrong the moment routing sends a request somewhere we did not
predict. It would also have to model cache-write versus cache-read
multipliers per model, which is exactly the arithmetic the provider has
already done.

What we do record, on every `span.model_request_end`:

- `model_usage.cost` — **as a string.** It arrives as a JSON float
  (`7.3e-06`), and money that round-trips through binary floating point
  stops adding up.
- `model` and `provider` — which model *actually* answered. With routing,
  the agent snapshot is a request, not a record.
- `generation_id` — the provider's own handle, so our sum can be
  reconciled against their invoice rather than trusted.

One bug this found: we were reading `cache_creation_tokens`, and the real
key is **`cache_write_tokens`**. Every cached write had been silently
dropped.

## Runtime is the part we price

Nobody charges us per session-hour; it is the sandbox, the worker and the
database standing by. $0.08 matches the reference to the cent.

**Measured on `events.created_at`, never `processed_at`.** That column is
a sequence number wearing a timestamp — under a burst it advances one
microsecond per event however long the work took — and it looks enough
like a clock that billing on it would understate every busy session to
near zero. The reference has the same design and reports `active_seconds`
separately for the same reason.

The session's status bracket is an aggregate over threads, so concurrent
threads are counted **once**. That is what the reference's
`usage.active_seconds` means, as distinct from `stats.active_seconds`,
which sums each thread's own time.

Runtime is not a rounding error. A real turn measured here:

```
model cost   $0.000144   (two requests)
runtime      $0.000225   (10.14s at $0.08/hour)
```

For short, cheap turns the standing charge is the **larger** line.

## USD is the credit

No separate unit. The reference reports money as an integer minor unit in
a string with a currency, and so do we:

```json
"list_cost": {"amount": "1", "currency": "USD"}
"budget":    {"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}}
```

Integer **cents, rounded up** — inferred from two live sessions and
checked: $0.0073 came back as `"1"`, and $0.0463 as `"5"` (that one
including a $0.01 web search).

**Rounded once, over the total.** Rounding each request to a cent would
overcharge a $0.00004 call by three orders of magnitude — which is why
the reference puts `cost` on cumulative `session.usage` and never on a
single request.

A credit that is always worth one cent is a cent with extra steps. If we
later want margin or decoupling from provider pricing, that is a
multiplier at one boundary and the event shape does not change.

## Where it lives

`projections/cost.py` — pure functions over an event list, like every
other projection. Nothing is cached; `session.usage` is recomputed from
the log each time it is emitted, and `sessions.usage` is a cache of that.

```python
model_cost(events)     -> Decimal   # summed from the providers
active_seconds(events) -> Decimal   # created_at, aggregate over threads
runtime_cost(events)   -> Decimal   # active_seconds x $0.08/hour
list_cost(events)      -> Decimal   # the two added
as_money(usd)          -> dict      # {"amount": "<cents>", "currency": "USD"}
```

## Not built

- **`budget` / `affordable()`.** `sessions.budget` has no column,
  `SessionSnapshot.budget` always reads `None`, and the check did not
  survive the move to Temporal — `ThreadTurn.run` has no `affordable`
  gate. The stop reason it should produce is `budget_reached`, which is
  the reference's own name for it.
- **A `bearer` split** between user-borne and platform-borne spend, so
  retries, compaction and our own bugs can be told apart from work done
  on the user's behalf. Note that the reference already draws this line
  for runtime: `rescheduling` time does not accrue.
- **Reconciliation** against the provider's invoice, which is what
  `generation_id` is recorded for.
