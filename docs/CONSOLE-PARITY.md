# Console parity — the diff log

The Claude Managed Agents console is the design target the same way it is the
behaviour target. Each round: look at the console, name what is different,
close it, look again. This file is the running log so a later round does not
re-discover a difference an earlier one already decided against.

Tokens are not guessed — they are read out of the console's own stylesheet
(`--cds-*`, 598 custom properties) and copied into `ui/src/app.css`.

## Round 1 — the shell was wrong

| # | Console | Ours (before) | Verdict |
|---|---|---|---|
| 1 | 48px left icon rail, expandable to a labelled sidebar; nav groups (`Managed Agents` → Agents, Sessions) | top nav bar, two links | **fix** |
| 2 | Lists are **tables**: select-all checkbox, ID, Name, Model/Agent, Status, Created, Last updated, Actions | card rows with an avatar | **fix** |
| 3 | Full ID in mono with a copy button, truncated by CSS not by JS | `short()` chops the middle, uncopyable | **fix** |
| 4 | Status is a **pill** (`Idle`, `Active`) | a coloured dot | **fix** |
| 5 | Search box + filter dropdowns (Created, Status, Agent, Deployment) | none | **fix** (search + status/agent; no Deployment — we have none) |
| 6 | Skeleton rows while loading | the word `Loading…` | **fix** |
| 7 | Detail pages open under a breadcrumb (`Sessions / sesn_…`) | no breadcrumb | **fix** |
| 8 | Session header = stat tiles: Duration, Tokens, Cost, Last activity — each with a tooltip that breaks the number down | one flat `1.2k / 418` line | **fix**, minus Cost |
| 9 | Right panel tabs: Session, Events, **Tools**, **Resources**, Threads, each suffixed `(empty)` when empty | Session, Events, Threads, no counts | **fix** |
| 10 | Session tab is a two-column table with a `Session / Value` header | a bare `<dl>` | **fix** |
| 11 | A Usage table: input, output, cache read, cache write, active time | nothing | **partial** — we have no cache columns |
| 12 | Agent/environment references are **chips with a hover card** | plain text | **fix** (chip; hover card deferred) |
| 13 | Transcript has per-thread tabs, `Thought for 1.3s`, per-message `↑7.2k ↓171` | one flat stream | round 2 |
| 14 | Cost sparkline over the session's lifetime | — | **skip**: we do not price tokens. Noted, not faked. |
| 15 | `1.00×` transcript playback speed | — | **skip**: replay is not a thing we have |

Deliberately not copied: the console's other nav groups (Playground, Batches,
Vaults, Memory stores, Deployments). The scope is agents and sessions.

## Round 2 — the table was a picture of a table

Round 1 made the lists *look* like the console's. They still did not *do* what
the console's do: a checkbox that selects nothing, no row menu, no way past the
first screenful.

| # | Console | Ours (before) | Done |
|---|---|---|---|
| 16 | `⋯` row menu: open, copy, and the destructive verbs | nothing | yes |
| 17 | Bulk bar once rows are selected | checkboxes that did nothing | yes — archive / delete |
| 18 | Pagination under the table | the whole list, always | yes — 25/page |
| 19 | Model id truncates with `…` | pushed Created off-screen | yes |
| 20 | Session header `Actions` menu, and an interrupt | only Rename | yes |
| 21 | `↑7.2k ↓171` under the message it paid for | nothing | yes |
| 22 | `Thought for 1.3s`, collapsed | `agent.thinking` dropped on the floor | yes — collapsed `Thought` |

Two of these needed the API to grow, because the console's menu is only honest
if the verbs work: `POST /v1/sessions/{id}/archive` and `DELETE
/v1/sessions/{id}` now route to the `store.sessions` functions that had been
written for them and never reachable. Interrupt needed nothing new — it is a
`user.interrupt` event, and the worker already stops when it reads one, which
is exactly how the reference has no interrupt verb either.

`span.model_request_end` already carried `model_usage`, so #21 is a projection
change, not a schema one: `to_transcript` now carries a request's usage forward
onto the agent item it produced.

## Round 3 — small lies

| # | Was | Now |
|---|---|---|
| 23 | Session title rendered in mono even when it was a name a person typed | mono only when the title *is* the id |
| 24 | A full-width "× Hide inspector" bar the console does not have | the panel icon, at the end of the tab strip |
| 25 | Clicking a message opened its event, with nothing to say so | a `Select event` control on block hover |
| 26 | No focus ring | `:focus-visible` outline in the accent colour |

### A bug the parity work turned up

Watching the network while an *idle* session sat open: four requests every
twelve seconds, forever. The stream hangs up when a session settles (by
design — that is how a session someone else restarts gets noticed), the browser
reconnects a few seconds later, and the handler restarted from `cursor = None`
and **replayed the entire log**. Every replayed event fired the client's
refresh, which refetched session, transcript, events, previews and threads.

The cost grew with the length of the log — precisely what the cursor in that
function was introduced to prevent, undone at the reconnect boundary.

The fix is the one SSE already ships: stamp each event with `id:` (its
`processed_at`) and resume from `Last-Event-ID` on reconnect. The client also
stops reconnecting to a terminated session, which will never produce anything
again. Idle traffic over the same twelve seconds went 4 requests → **0**, with
live streaming unchanged (verified by sending a message and watching the turn
arrive without a manual refetch).

## Deferred, with reasons

- **Per-thread transcript tabs.** The console's `probe | probe-coord` tabs are
  the multiagent axis. We have one thread per session until P6, so the control
  would have exactly one tab. It also needs `thread_id` on the wire, which
  `event_json` currently drops. Revisit with P6.
- **Cost, and the cost sparkline.** We do not price tokens, and inventing a
  number to fill a tile is worse than an absent tile.
- **`1.00×` transcript playback.** Replay is not a thing we have.
- **Light theme.** The tokens are in place for it; nothing reads them yet.

## Round 4 — the transcript

The lists had converged; the transcript had not. Read against the console's own
computed styles rather than by eye:

| # | Console | Ours (before) | Done |
|---|---|---|---|
| 27 | Speaker is a small bordered pill, tinted per agent (`2px 6px`, `5.5px` radius, `rgba(255,255,255,.05)` on a `.1` border) | a square avatar with initials | yes |
| 28 | Every utterance sits in its own bordered card | bare text on the panel | yes |
| 29 | Inline `code` is a chip — faint fill, `.1` border, and **red** (`#ec7e7e`) | nothing | yes |
| 30 | Markdown rendered: bold, lists, fences | raw `**asterisks**` on screen | yes |
| 31 | `↑7.2k ↓171` right-aligned and dim | left-aligned, competing with the message | yes |
| 32 | `Find in transcript` above the log | nothing | yes |
| 33 | A floating jump-to-latest button | nothing | yes |
| 34 | Tool output on a recessed band inside the card | a full-bleed black block | yes |

### The truncation was ours, and it read as a rendering bug

Every agent answer stopped mid-sentence. Not styling: `preview()` clips message
text to 200 characters, which is correct for the inspector's one-line column
and wrong for the transcript, where a person is reading the answer. `preview()`
now takes `clip`, and `to_transcript` passes `None`.

### Markdown without a markdown library

`ui/src/prose.tsx` handles what models actually emit — bold, italic, inline
code, fenced blocks, bulleted and numbered lists — in about sixty lines, and
everything it does not understand falls through as plain text. Unrendered
syntax is legible; mangled output is not.

It is hand-rolled for one reason: every branch returns React elements, so there
is no `dangerouslySetInnerHTML` anywhere. Agent output is model-generated text
we do not control, and it can never become markup. A markdown library would
need a sanitiser bolted alongside it to make the same promise.

Still not copied: the per-thread activity timeline above the console's
transcript (the coloured Gantt strip). It is the multiagent view, and it waits
on P6 with the thread tabs.

## The contract the UI depends on

The backend is someone else's to change; this UI only consumes `/v1`. What it
reads, so drift is detectable:

| Endpoint | Shape the UI relies on |
|---|---|
| `GET /agents`, `/agents/{id}` | `id, name, version, model.id, system, tools[], created_at, updated_at` |
| `GET /sessions`, `/sessions/{id}` | `id, title, status, agent_snapshot, sandbox_id, usage{input_tokens,output_tokens}, archived_at, created_at, updated_at`; list rows also carry `agent_name` |
| `GET /sessions/{id}/transcript` | blocks of `kind: block\|gap\|error\|terminated\|queued`; block items carry `type, id, preview, usage?` |
| `GET /sessions/{id}/events` | `id, type, processed_at`, payload flattened; `?preview=1` adds `preview` |
| `GET /sessions/{id}/threads` | `id, agent_name, parent_thread_id, status` |
| `GET /sessions/{id}/events/stream` | SSE, `id:` = `processed_at`, resumes from `Last-Event-ID` |
| `POST /sessions/{id}/events` | accepts `user.message` and `user.interrupt` |
| `POST /sessions/{id}/archive`, `DELETE /sessions/{id}` | the row menu's destructive verbs |

### The list endpoints are paged, and page one is not the answer

Checked after the backend grew pagination: every list route now returns
`{data, has_more, next_page, prev_page}`, and `_page.params` defaults to
**50** (events 100, `MAX_LIMIT` 200). The client unwrapped `.data` and threw
the rest away.

This UI searches, sorts and filters across the whole set, so a silently
truncated list is not "most of it" -- it is a wrong answer rendered
confidently. Measured with 59 agents present: a bare `GET /agents` returned
50, short by 9, with no visible sign. `api.ts` follows `after` until
`has_more` is false.

The follow loop has a page cap, because otherwise one pathological log is an
unbounded fetch. Hitting the cap is surfaced on the screen rather than
quietly rendering a prefix -- the same failure the truncation itself was.

New fields the API now offers and the UI does not read yet: agents carry
`current_version`, `description`, `archived_at`, `metadata`. `current_version`
is what the version selector will want at P5.

## Round 5 — density, and the event pane

Three complaints, all fair, all the same underlying thing: our transcript spent
too much vertical space on machinery and not enough on what was said.

| # | Console | Ours (before) | Done |
|---|---|---|---|
| 35 | Header and composer stay put; only the transcript scrolls | the page scrolled *and* the transcript did, two bars racing | yes |
| 36 | Toolbar over the transcript: `− 1.00× +`, copy, download | find box only | yes |
| 37 | A tool call is **one line** — `bash  echo one` with `1.8s` right-aligned, expandable | a full-width card with a black output band | yes |
| 38 | `Thought for 1.7s` is one line too | a dashed button reading `Thought…` | yes |
| 39 | Events are a **table**: Event / Preview / Time, one line each, family dimmed and verb coloured | rows that expanded inline and shoved the list around | yes |
| 40 | Clicking an event opens a **detail pane below** the list, list keeps its place | inline expansion | yes |
| 41 | Selecting an event highlights the matching thing in the transcript | no link between the two | yes |
| 42 | Round send button inside the composer | a bright rectangle beside it | yes |

### Durations without a backend change

The console shows how long each tool call took. Transcript items carry only
`type, id, preview, usage` — no timestamps. But the events list already has
`processed_at` for every event, and the session screen already fetches it for
the inspector. So the id→timestamp map is built there and handed to the
transcript, and a call's duration is the gap between its `tool_use` and its
`tool_result`.

Checked against reality rather than eyeballed: `sleep 4` reads **4.0s**,
`sleep 6` reads **6.0s**, and the trivial calls read 13–36ms.

### The Radix panel bug worth remembering

`.tabbody { display: flex }` out-specifies the `hidden` attribute Radix puts on
the panels it is not showing, so all four laid out at once and split the
inspector's height four ways — the Session tab rendered 123px tall with every
row present but clipped. `display: none` restored for `[hidden]` and
`[data-state="inactive"]`.

## Round 6 — the inspector is furniture, not fixture

| # | Console | Ours (before) | Done |
|---|---|---|---|
| 43 | Drag the seam to resize the inspector | fixed 340px | yes — 260–720, double-click resets |
| 44 | `×` closes it, from inside the panel | a panel icon in the tab strip | yes |
| 45 | Reopen from an **Inspector toggle in the transcript toolbar**, pressed-state and all | a stub button floating where the panel had been | yes |

The reopen affordance is the detail worth copying. Leaving a stub where the
panel was keeps paying for the panel in layout after you asked for it to go;
putting the toggle in the toolbar means closing it actually gives the
transcript the whole width (409px → 912px here).

Pointer capture, not window listeners: the cursor outruns a 7px handle
immediately, and capture is what keeps the moves coming. While dragging, the
transcript and panel stop taking pointer events so nothing selects text
underneath.

Measured: a 120px drag moves 360 → 480; the width survives reload; the clamps
hold at 260 and 720 so the transcript can never be squeezed out of existence.

Still not copied: the thread activity timeline (the coloured strip with the
time tooltip). P6, with per-thread tabs.

## Round 7 — one box per model request

The console draws a border around each model-request cycle in the event list,
so a turn's machinery reads as a unit and the session's lifecycle events sit
outside it. The rule, derived from the console's own ordering and then checked
against our log:

- a group opens at `span.model_request_start`
- it absorbs the `span.*` and `agent.*` events that request produced
- it closes at the next request start, or at any `user.*` / `session.*` event,
  because those are the session talking rather than the request

Run over a real session it reproduces the console's shape exactly: 12 groups,
every one beginning at a request start, no lifecycle event inside any of them,
36 rows left at the top level.

Grouping is suppressed whenever a type filter is on. A filtered list has holes
in every cycle, so the boxes would be drawing a structure that is no longer
there.

### The resize clamp was only half a clamp

Testing the grouping at a 720px panel showed the bug the previous round left:
the width was clamped to the panel's own bounds, so a wide drag squeezed the
transcript to ~130px and the toolbar collided with the tab strip. The panel now
also yields to a minimum for the transcript, and a width stored on a wide
window is re-clamped on mount and on resize rather than stranding the
transcript on a narrow one.

Not copied, deliberately: the thread activity timeline. It is the multiagent
view and waits for P6.

## Round 8 — what is still different

Compared screen by screen against the live console.

| # | Console | Ours | Verdict |
|---|---|---|---|
| 46 | Session header is **one line**: title, status, chips, then stats as inline icon+value pairs | three stacked rows — title, then id+chips, then a row of tile boxes | **fix** — costs ~80px of transcript for nothing |
| 47 | Session tab is bare label/value pairs, tight | has a `Session / Value` header row and heavier rows | **fix** |
| 48 | Usage counts tool calls (`Web searches  3`) | tokens and event count only | **fix** — we can count them |
| 49 | Agents list has a **Status** column (`Active`) | shows `Version` instead | **fix** — the contract now carries `archived_at` |
| 50 | Table rows ~35px | ~43px | **fix** — fewer rows per screen for no gain |
| 51 | "12 hours ago" | "12h ago" | **fix** — the abbreviation saves nothing at this width |
| 52 | `⋮` overflow beside Actions | Actions only | skip — ours holds the same verbs already |
| 53 | Cost tile and cost-over-time chart | — | skip, as before: we do not price tokens |
| 54 | Thread activity timeline | — | skip: P6 |

### Closed in this round

The header was the expensive one. Three stacked rows — title, then id and
chips, then a row of tile boxes — became one line carrying the same facts, with
each stat an icon and a value and its explanation in the tooltip. **110px of
chrome down to 32px**, all of it handed to the transcript.

Also: the Session tab lost its `Session / Value` header row (the Usage table
keeps its own, as the console's does), Usage gained tool-call and
model-request counts, the agents list shows `Active`/`Archived` rather than a
version pill now that `archived_at` is on the wire, table rows went 43px → 36px,
and relative times are spelled out.

`ago()` returning "12 hours ago" instead of "12h ago" is the sort of change
that looks like a downgrade in a diff and is not: at these column widths the
abbreviation saved one character and cost a beat of decoding.
