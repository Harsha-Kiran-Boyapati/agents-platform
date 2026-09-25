# agents-platform

A runtime that runs agents **as data**: an agent is a row, a session is a
run, and an append-only event log is the only store. Modelled on Claude
Managed Agents, which is the conformance target rather than a dependency —
`docs/VERIFICATION.md` lists every behaviour we copy and the evidence for it.

The through-line: **the log is the state.** Recovery replays it, compaction
folds it, and three projections read it. Nothing caches a view.

## Run it

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
createdb agents_platform
PLATFORM_DATABASE_URL=postgresql:///agents_platform .venv/bin/python serve.py
```

Then <http://127.0.0.1:8080>. `PLATFORM_DATABASE_URL` defaults to
`postgresql:///cs329z`, which is where this lived before it was its own
repo — set it, or `createdb cs329z` and ignore it.

Needs Postgres and an OpenRouter key (`OPENROUTER_API_KEY`, or an `sk-or-`
value in `ANTHROPIC_AUTH_TOKEN`). Agents run **Muse Spark 1.3 Contributor**;
we own the client, so we are not bound to Anthropic models.

```bash
A=$(curl -s localhost:8080/v1/agents -d '{"name":"demo","system":"Terse. Use bash."}' | jq -r .id)
S=$(curl -s localhost:8080/v1/sessions -d "{\"agent\":\"$A\",
     \"initial_events\":[{\"type\":\"user.message\",
     \"content\":[{\"type\":\"text\",\"text\":\"run: echo hello\"}]}]}" | jq -r .id)
curl -sN localhost:8080/v1/sessions/$S/events/stream
curl -s  localhost:8080/v1/sessions/$S/transcript | jq
```

Open <http://127.0.0.1:8080> for the UI: **Agents** and **Sessions**, a
transcript grouped by speaker with gap dividers, a composer, and an event
inspector with a preview column.

## Layout

Dependencies point **downward only**. Every arrow crossed the wrong way is
the contract leaking.

```
ui/           the UI: React + Vite, two screens, built to ui/dist
api/          HTTP: routes, SSE           the surface
harness/      step, compact, client       PURE: events in, events out
              activities, workflows       the eight activities, ThreadTurn
              worker                      the Temporal worker + signal-with-start
projections/  messages, transcript, trace derived views, nothing cached
store/        events, sessions, agents    DUMB: rows in, rows out
tools/        bash
sandbox/      local (E2B later)
```

`harness/` imports no store and no HTTP; `store/` does not know what a turn
is; `runtime/` is the only place that knows both. The module imports nothing
from the repo root, which is why `06-platform/harness/` can share a name with
the repo's `harness/` harmlessly.

## What works

P1 (agents, sessions, the log, the loop, the API, the UI) and most of P3
(interrupt, retries, lifecycle, recovery).

## What P1 does

Create an agent → create a session → send `user.message` → a hand-rolled loop
calls the model, runs `bash` in a per-session directory, and appends every
event → read it back as events, an SSE stream, or a transcript. Turn two
resumes from the log alone; there is no resume path because resume is the only
path.

## Three things the reference taught us

- **There is no turn.** Two `user.message` events can land inside one
  `running…idle` period, and a period can contain zero model requests. So no
  `turn_id`, and no projection groups by one.
- **`processed_at` is the order** — a sequence number wearing a timestamp,
  monotonic even across concurrent threads. So no `seq` column.
- **`processed_at: null` means it never happened**, not "pending". A
  terminated session keeps an unprocessed event forever, so every projection
  filters it.

`docs/FINDINGS.md` has the traces behind each.

## Docs

| | |
|---|---|
| `docs/SPEC.md` | nouns, decisions, components, phases |
| `docs/API.md` | tables, endpoints, dry runs |
| `docs/HARNESS.md` | the loop contract |
| `docs/RUNTIME.md` | failure, resume, compaction, traces |
| `docs/FINDINGS.md` | what the live reference actually does |
| `docs/VERIFICATION.md` | conformance target: behaviour → obligation → phase |
| `docs/UI.md` | the two screens, after P1 |

## Tests

```bash
python -m pytest tests/ -q      # 24, no network: the model is injectable
```
