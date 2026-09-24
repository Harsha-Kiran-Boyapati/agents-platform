# The UI

Modelled on the Claude Console's Managed Agents screens, read 2026-09-24.
**Two items in the left nav: Agents and Sessions.** Nothing else —
deployments, environments, vaults and memory stores are out of scope, so
their nav entries are too.

The UI is a **consumer of the API, never a second path to the data.**
Every view below is a `GET` we already owe; where it isn't, that is a gap
and it is listed.

## Screens

### `/agents` — list

Columns: **ID · Name · Model · Status · Created · Last updated · Actions**.
Filters: created-range, status. One primary button: *Create agent*.

    GET /v1/agents?status=&created_gte=

### `/agents/{id}` — detail

Header: name, status badge, **Start session** button, id, last-updated.
A **version selector** (`Version: 1 · Latest`) and a **Rendered / Raw**
toggle — raw being the JSON the API returns, which is the honest way to
show a resource whose shape is a contract.

Sections, in order: **General** (name, model, description, system
prompt) · **Tools** (built-in toolset, a permissions count with its
policy, add MCP server, add custom tool) · **Skills** · **Multiagent**
(subagents, advisor).

    GET /v1/agents/{id}
    GET /v1/agents/{id}/versions          -- the version selector
    GET /v1/sessions?agent_id={id}        -- the Sessions tab

Only General, Tools and Multiagent have content for us. Skills is out of
scope, so the section goes rather than rendering an empty shell.

### `/sessions` — list

Columns: **ID · Name · Status · Agent · Cost · Tokens in/out · Created ·
Actions**. Cost renders as `US$0.02 / US$0.10` — spent against budget.
Tokens render as `39.7k / 476` with the cache split on hover. Filters:
created-range, agent, status.

    GET /v1/sessions?agent_id=&status=&created_gte=

### `/sessions/{id}` — detail

The screen that matters. Three regions:

**Header** — title with inline rename, status, agent and environment
cards, duration (*wall-clock* vs *active*), tokens with the cache
breakdown, cost against budget, last activity. That is `stats` and
`usage` rendered literally.

**Transcript + composer** — see below.

**Inspector panel**, tabbed: `Session` · `Events` · `Tools` ·
`Resources` · `Threads`, with empty tabs marked `(empty)` rather than
hidden — so you can tell "no threads" from "threads not loaded".

## The transcript

Grouped **by speaker, with gap markers** — never by turn, because there
is no turn (`FINDINGS.md` §1, §8). Alternating `User` / `<agent name>`
blocks stamped with the first event's time, and between activity periods
a divider like `12:26 (1m 11s)`.

Inside an agent block: `Thought for 1.3s` for `agent.thinking` (a
duration, no content), tool cards with name, input, duration and
`↑5.5k ↓131` token deltas, then the message text. Parallel tool calls are
**two stacked cards**, matching the two events. Long messages truncate
behind *Read more*.

Every element carries a **Select event** affordance back to the
underlying event. The transcript is a projection with back-links, not a
separate record — which is the whole argument for `to_transcript()`
living beside `to_messages()` and `to_trace()`.

## The Events tab, and the Preview column

A flat table: **Event · Preview · Time**, plus *Copy events* and
*Download events*. The Preview column is a per-type one-line summariser,
and it is the most directly copyable thing in the console:

| type | preview |
|---|---|
| `user.message` / `agent.message` | the text |
| `agent.tool_use` | the input JSON — `{ "command": "echo A" }` |
| `agent.tool_result` | the result text, errors included verbatim |
| `span.model_request_end` | `10 input → 148 output, 4,962 cache read, 359 cache write` |
| `session.status_idle` | the stop_reason **type** — `end_turn`, `requires_action` |
| `user.tool_confirmation` | `Allowed` / `Denied — not allowed` |
| `session.thread_status_*` | the agent name |
| `session.usage` | *raw JSON, truncated mid-string* |

That last row is the one place the console visibly gave up — a summariser
with no case for `session.usage` falls back to dumping JSON that cuts off
at `"ephemeral_1h_i`. Worth doing better, since usage is the row an
operator most wants to read at a glance.

So `preview(event) -> str` is a small, total function over event types,
and it belongs in `projections/transcript.py` next to the block grouping.

## States the transcript must render

Verified on a terminated session and a multiagent one (`VERIFICATION.md`,
*The UI*). These are the cases a naive transcript gets wrong:

- **A queued or orphaned event** — `processed_at: null` — renders as a
  greyed block with a **`Queued`** badge. Never folded in as if it were
  sent. A session that terminates first leaves one there permanently, so
  this is not a transient state.
- **`session.error`** renders as a distinct **Error** block inside the
  transcript, followed by `Session terminated`. Errors are content, not a
  toast — they belong in the scroll where the failure happened.
- **A dangling reference degrades.** With its environment deleted, the
  session header swapped the named environment card for a bare id with a
  *Copy ID* button. It did not error or blank the page.
- **Writability follows status.** A terminated session replaces the
  composer with `Session is archived`.

## Multiagent in the transcript

- **Thread filter chips** above the transcript (`probe | probe-coord`) —
  a filter on `thread_id`, so one screen serves both the session view and
  a single agent's view.
- **Delegation renders as a mention block**: `@probe` followed by the
  task text, inside the coordinator's block.
- **The child is a speaker like any other** — its reply is its own block,
  headed by the child agent's name, with the incoming task quoted above
  it. So `agent.thread_message_sent` / `_received` are first-class
  transcript blocks, not metadata.

## Gaps this opens in the API

Things the screens need that `API.md` does not yet promise:

1. **The sessions list embeds the agent's *name***, not just its id —
   otherwise the list is an N+1. Either embed a `{id, name}` stub on each
   row, or accept the extra call.
2. **List filters** beyond `agent_id`: `status` and a created-range on
   both list endpoints.
3. **`GET /v1/agents/{id}/versions`** exists in `API.md` at P5; the
   version selector needs it, so the UI's agent detail is P5-gated or
   ships without the selector.
4. **A tools view for a session** — the inspector's `Tools` tab lists
   what the session can call, which is `agent_snapshot.tools` and needs
   no new endpoint.

## Built

`ui/` — **React 19 + Vite + TypeScript**, with Radix for dialog and tabs.
Builds to `ui/dist` (93 kB gzipped) and is served by the API at `/`, so
there is one origin and no proxy in production. `npm run dev` proxies
`/v1` to `:8080` for hot reload.

Four screens on hash routes: `#/agents`, `#/agents/{id}`, `#/sessions`,
`#/sessions/{id}`. Implemented: speaker-grouped transcript with gap
dividers, live refresh over SSE, a composer, a collapsible inspector, an
event list with type filters and **per-event JSON detail**, and create
dialogs for both agents and sessions. Not implemented: the version
selector (needs P5).

### Why React, and why not the AI SDK

It started as vanilla JS with no build step — defensible for P1, but it
failed on a concrete bug, not on taste:

> Typing into the composer while the agent worked **destroyed the draft.**
> Every SSE event re-rendered the whole screen, so the textarea was a new
> DOM node and the text and cursor went with the old one.

That is reconciliation, which is the one thing a framework does that is
genuinely hard to hand-roll. The React version keeps the draft, the focus
and the node across refreshes; the same probe that failed before now
returns `draftSurvived: "draft I was typing", stillFocused: true`.

**Vercel AI SDK: rejected.** `useChat` speaks its own data-stream
protocol. Adopting it means either bolting a chat-shaped endpoint onto
the API or discarding the event vocabulary this module exists to model —
spans, statuses, `requires_action` worklists, cross-posted thread events.
Its abstraction is a chat box; ours is an event log that renders as one.

**Radix: adopted**, for dialog and tabs only. Headless, so the CSS
survives, and it brings focus-trapping and keyboard tab navigation the
hand-rolled versions lacked. No Tailwind, no shadcn.

One gotcha for whoever automates against this: Radix tabs listen on
pointer events, so a programmatic `element.click()` does **not** switch
them. Drive them with a real click.

### Two bugs the UI found in the API

Worth recording because they argue for building a UI early: session token
totals were computed for `session.usage` but never written to the session
row (every list showed `0 / 0`), and the vanished-sandbox path `return`ed
from inside a `try`, so the `finally` reset the status from `terminated`
back to `idle`. Neither had failed a test.

The three API gaps UI.md predicted were closed to serve the screens:
`agent_name` embedded on session rows, a `status` filter, and
`GET /events?preview=1`. The default event wire shape is unchanged.

**The claim held.** Every screen is `GET`s plus two writes that already
existed. Nothing in the UI forced a change to the event model, the
projections, or the store.

## Where it sits in the phases

Not P1. P1 has no UI and proves the loop end to end through the API
alone. The UI is the first *consumer* built on it, and it is a good one
precisely because it is read-mostly: everything above is `GET`s plus two
writes already in the plan (`POST .../events` for the composer,
`POST /v1/sessions/{id}` for rename).

Building it right after P1 is a real test of the claim that the API is
the surface — if a screen needs something the API cannot serve, the API
was wrong, not the screen.
