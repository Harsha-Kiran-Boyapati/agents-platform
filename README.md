# agents-platform

A runtime that runs agents **as data**: an agent is a row, a session is a
run, and an append-only event log is the only store. Modelled on Claude
Managed Agents, which is the conformance target rather than a dependency —
`docs/REFERENCE.md` lists every behaviour we copy and the evidence for it.

The through-line: **the log is the state.** Recovery replays it, compaction
folds it, and three projections read it. Nothing caches a view.

## Run it

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
createdb agents_platform
PLATFORM_DATABASE_URL=postgresql:///agents_platform .venv/bin/python serve.py
```

Then <http://127.0.0.1:8080>. `PLATFORM_DATABASE_URL` defaults to
`postgresql:///agents_platform`, so the `createdb` above is all you need.

### Deploying it

```bash
PLATFORM_API_TOKEN=... OPENROUTER_API_KEY=... E2B_API_KEY=... docker compose up -d
```

Then <http://localhost:8080>, which asks for the token once and remembers it.
Set `PLATFORM_PORT` if something on the host already holds 8080.

Four processes: API, Temporal worker, Temporal server, Postgres. One image for
the API and the worker, since they run the same code and differ only in which
process starts. `PLATFORM_SANDBOX` defaults to `e2b` in compose — the opposite of
the library default — because anything reachable over a network must not run the
agent's shell on the host.

`temporalio/auto-setup` is not what you would run for real: it provisions its own
namespace on boot and keeps state in the application's Postgres. For a showcase
that is the right trade.

#### On a public machine

```bash
# on the server, in a checkout of this repo, with a .env holding the four secrets
PLATFORM_DOMAIN=agents.example.com docker compose --profile prod up -d --build
```

The `prod` profile adds two services: **Caddy**, which obtains and renews the
HTTPS certificate and is the only thing listening publicly (80, 443), and a
**nightly `pg_dump`** into `./backups`, seven kept. Without a domain,
`<ip-with-dashes>.sslip.io` resolves to the machine and Caddy can get a
certificate for it.

Things that are true on purpose, each of which was false until it was checked:

- **Every other port is bound to `127.0.0.1`.** Docker's published ports bypass a
  host firewall like ufw, so `7233:7233` was Temporal's control plane -- list,
  terminate, read every conversation in workflow history -- open to the internet.
- **Sandboxes reach only `PLATFORM_SANDBOX_HOSTS`**, package registries by
  default, on both backends (#25). Checked live: `pip install` works and
  `example.com` is cut at the TLS handshake.
- **A sandbox that outlives its timeout pauses instead of being destroyed**
  (#24), and every command pushes the deadline out. Before, a turn past 15
  minutes silently reverted the session's files.
- **A backup waits for the schema.** The first one used to run before the API
  created its tables and kept a valid, empty dump; and `pipefail` stops a failed
  `pg_dump` from being saved as a small, valid-looking file.

Backups land on the same machine. Copying `./backups` elsewhere is still to do.

#### Inviting people

Your token is the admin key. Everyone else gets one of their own (ADR-0013):

```bash
PLATFORM_API_TOKEN=<admin token> deploy/invite.sh alice        # default cap
PLATFORM_API_TOKEN=<admin token> deploy/invite.sh alice 250    # $2.50
```

The key is printed once and cannot be recovered. They paste it into the token box;
they see only what they create, cannot reach anyone else's sessions, and cannot
spend past their cap. `GET /v1/keys` shows each person's spend; `POST
/v1/keys/{id}` changes a cap and `/revoke` ends a key at once.

Four settings, all with defaults, set in the server's `.env`:
`PLATFORM_DEFAULT_CAP_CENTS` (100), `PLATFORM_MAX_RUNNING` (2 running sessions per
key), `PLATFORM_MAX_SESSIONS_PER_HOUR` (20) and `PLATFORM_TOTAL_CAP_CENTS`, a ceiling
over **all guests together** (1000 in compose; unset means none). Only model spend counts
against a cap, not sandbox time.

#### Signing in with Google (ADR-0014)

You sign in as the admin with Google too: put your address in `PLATFORM_ADMIN_EMAILS`
(comma-separated), and the login page needs no token. The **People** screen is where you
invite someone, set their cap, and revoke them. The token still works for scripts.

Instead of handing someone a key, invite their email and they sign in with Google. From
the People screen, or from the API:

```bash
curl -X POST https://agents.example.com/v1/keys -H "authorization: Bearer $PLATFORM_API_TOKEN" \
  -H 'content-type: application/json' -d '{"email": "alice@gmail.com", "spend_cap_cents": 100}'
```

Google proves who they are; the invite is what lets them in. A Google account nobody
invited is told so and gets nothing. One-time setup, in the Google Cloud Console:
*APIs & Services -> Credentials -> Create credentials -> OAuth client ID -> Web
application*, with `https://agents.example.com` as an **authorized JavaScript origin**
(no redirect URI is needed). Put the client id in the server's `.env` as
`GOOGLE_CLIENT_ID` and redeploy. It is public, not a secret. With it unset, the login
page is the token box and nothing else changes.

#### Agent memory (`services/memstore`)

A separate service for agents' long-term memory, served at `/memstore` on the same host.
Its HTTP API is shaped like Anthropic's memory stores, so their SDKs work with
`baseURL: https://<domain>/memstore`. It runs in compose next to the API, on the same
Postgres server in its own `memstore` database (created on first boot, dumped nightly
with the rest). It needs two more secrets in the server's `.env`:

```bash
MEMSTORE_TOKEN_SECRET=$(openssl rand -hex 32)   # signs short-lived per-store tokens
MEMSTORE_ADMIN_TOKEN=$(openssl rand -hex 24)    # creates orgs and their API keys
```

Then make an org and its key once:
`curl -X POST https://<domain>/memstore/admin/orgs -H "authorization: Bearer $MEMSTORE_ADMIN_TOKEN" -H 'content-type: application/json' -d '{"name":"apps"}'`.
API and tests: [services/memstore/README.md](services/memstore/README.md).

To ship a change: `deploy/deploy.sh` (it deploys what is committed).

The documentation is published at `/docs/` on the same host, public, rendered from this
repository when the image is built. `python deploy/build_docs.py` builds it locally into
`docs_dist/`, which the app serves if it exists. What is on the site is a list in
`deploy/build_docs.py`, not everything in `docs/`.

Check a deployment the way a consumer sees it -- the eight acceptance steps
through the public API, a few cents of real spend:

```bash
PLATFORM_API_TOKEN=... python deploy/smoke.py https://agents.example.com \
  --kill-worker "ssh root@host 'cd /opt/agents-platform && docker compose kill -s KILL worker && docker compose up -d worker'"
```

Two things that cost debugging time and are worth knowing. Temporal binds the
container's address rather than loopback, so a healthcheck probing
`localhost:7233` is refused while the server is perfectly healthy — the
healthcheck uses `hostname -i`. And if something on the host already holds
`127.0.0.1:8080`, curl reaches *that* and not the container; `docker compose exec
api` is the unambiguous way in.

### Sandboxes

`PLATFORM_SANDBOX` selects where a tool's side effects land:

| value | |
|---|---|
| `local` (default) | a directory on this machine, confined by [Anthropic's Sandbox Runtime](https://www.npmjs.com/package/@anthropic-ai/sandbox-runtime) when installed: `npm i -g @anthropic-ai/sandbox-runtime`. Reads and writes are restricted to the instance and the network is closed. **Without `srt` it is `shell=True` on the host** — never behind a public URL |
| `e2b` | a real sandbox off this machine. Needs `E2B_API_KEY` |

`PLATFORM_SANDBOX_HOSTS` is a comma-separated allowlist for `local`, empty by
default — `srt` refuses a `*` pattern outright, so there is no unrestricted mode.
`PLATFORM_SANDBOX_ROOT` moves the sandbox root, which defaults to
`/tmp/agents-platform`: it has to be short, because `srt` opens a Unix socket
under it and macOS's real temp root alone exceeds the ~104-byte path limit.

The default backend is `local` rather than whichever credential is in the environment, so
a machine with an E2B key does not silently start billing. An unrecognised value
is refused at startup rather than falling back — `PLATFORM_SANDBOX=E2B` typed
wrong must not quietly run shell on the host.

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

`docs/REFERENCE.md` has the traces behind each.

## Docs — read this when

Two of these are normative and the rest are journals. That distinction is the
point: `API.md` (the wire) and `ARCHITECTURE.md` (how it works, as built) must be
true at every commit, and a behaviour change updates them in the same commit. A
journal entry is dated and is *not* corrected — it records what was true then,
which is why it cannot rot. `tests/test_docs.py` checks that every file and symbol
`ARCHITECTURE.md` names still exists.

| read | when |
|---|---|
| **`CONTEXT.md`** | first, always. The glossary — what a turn, thread, event and projection mean here, and which words to avoid |
| **`docs/ARCHITECTURE.md`** | **normative.** How the platform works as built: processes, the turn loop, the sandbox lifecycle, failure and recovery, cost, auth, configuration, and what it cannot do yet |
| **`docs/adr/`** | you are about to change something and want to know why it is the way it is. Numbered, immutable, one paragraph each |
| **`docs/API.md`** | **normative.** Tables, endpoints, wire shapes, and the divergences from the reference |
| `docs/ACCEPTANCE.md` | you want to know whether this works. Eight steps; when they pass, it works |
| `docs/TASKS.md` | you want to know what is left. The list lives in GitHub Issues; this holds the rules it follows |
| `docs/RUNTIME.md` | something failed and you need to know what happens next — recovery, compaction, traces |
| `docs/TEMPORAL.md` | you are changing the workflow or an activity |
| `docs/COST.md` | anything to do with money |
| `docs/SANDBOX.md` | **a proposal, not the built system.** Where the sandbox could go next: a smaller contract and a reserved mount layout |
| `docs/FILESYSTEM.md` | the reasoning trail behind `SANDBOX.md`; superseded by it |
| `docs/REFERENCE.md` | you want to know what Claude Managed Agents actually does, and what that obliged us to |
| `docs/UI.md` | you are changing a screen |

## Tests

```bash
python -m pytest tests/ -q      # 24, no network: the model is injectable
```
