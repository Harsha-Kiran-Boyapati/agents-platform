# What stands between this and a deployed showcase

`ACCEPTANCE.md` says when the platform *works*. This says what it takes to
put it somewhere other people can see it, which is a different list —
mostly infrastructure, and one genuine blocker.

Assessed 2026-09-25 against `7481331`. Every status below was checked in
the tree, not remembered.

## The blocker

**`sandbox/local.py` runs `subprocess.run(command, shell=True)` on the
host.** Behind a public URL that is remote code execution as the
application user: anyone who can send a message gets the model to run
shell wherever the API runs.

This is not hardening. It is the reason the current build cannot be
deployed at all, with or without auth.

| option | cost | |
|---|---|---|
| **E2B** — fill in `sandbox/e2b.py`, which is **empty** | ~a day | the right answer |
| Docker per session | more ops, no vendor | fine if we would rather not add a dependency |
| Drop the shell tool for the demo | an hour | guts it — the bash tool *is* the interesting part |

The seam is already cut: `sandbox/__init__.py` defines four methods and a
test asserts the local implementation satisfies them, so swapping really
is one file. That was the point of writing the protocol down.

## The rest of the must-haves

| | status | note |
|---|---|---|
| **Sandbox isolation** | ❌ | above |
| **Auth** | ❌ **none anywhere** in `api/` | one bearer token in middleware; an hour. Without it a public URL is an open tap on the OpenRouter account |
| **Budget ceiling** | ✅ `7481331` | a turn is bounded by money, not a step count |
| **Tool output cap** | ❌ issue #2 | unbounded output is unbounded tokens, which is unbounded spend and a context overflow |
| **Deploy shape** | ❌ nothing exists | four processes: API, worker, Temporal, Postgres. No Dockerfile, no compose |
| **UI built** | ❌ `ui/dist` empty | the API already serves a "not built" page, which is at least honest |

On the deployment shape: a single small VM running `docker compose` has
the fewest moving parts and is the easiest to debug in front of someone.
`temporalio/auto-setup` covers Temporal for a showcase; it is not what you
would run for real, and that is fine to say out loud.

Secrets: `OPENROUTER_API_KEY`, `DATABASE_URL`, `TEMPORAL_ADDRESS`.

## What makes it a showcase rather than merely deployed

The demo is not "an agent replies." Everyone has that.

The differentiator is **auditability** — the event log and the Temporal
history side by side, where every decision is a durable event and every
model request is one scheduled activity carrying its own cost and the
provider's `generation_id`. That is the thing this architecture bought,
and it is the thing to put on screen.

Which makes **the gate** (issue #11) the one feature worth adding before
showing it:

> The agent wants to run `rm -rf build/`. Approve?
> — walk away, restart the worker, come back, approve, and the turn
> resumes.

Thirty seconds, and it demonstrates durable pause across a human
decision, which is the reason the harness exposes `step()` and not
`run()`. Without it the demo is a chat box with an unusually good audit
trail. With it, the architecture's whole point is visible in one
interaction.

**Scheduled runs** are the strong second — "it ran at 6am, here is the
log" — and they are nearly free because the workflow already exists.

## Cut

MCP servers, multiagent, webhooks, built-in file tools, memory stores.
All defensible; none of them get us deployed a day sooner. Ranked on
feature value they sit higher, which is exactly why this list is separate
from that one.

## The path

1. **E2B sandbox** — the only blocker with no workaround
2. **Auth** — one token
3. **Tool output cap** (#2) — spend control before it is public
4. **Dockerfile, compose, a VM**; build the UI
5. **The gate** (#11) — the thing worth showing
6. Scheduled runs, if there is time

1–4 is *deployed*. 5 is *showcasable*. Skipping 5 is the false economy:
it is the only step that makes the rest of the work legible to someone
watching.
