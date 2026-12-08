# Builder: design

Status: draft for review, 2026-12-08. Some of it is already built (marked
**built**); nothing else gets written until this is agreed.

## 1. What it is, as the demo shows it

A person opens [agents.harshakiran.com](https://agents.harshakiran.com), picks
**Builder**, and types "build a todo list with filters that survives a
reload". The chat on the left shows the agent writing files and running
commands; the panel on the right shows the app itself, running, and it updates
as the agent edits. They ask for a change ("add due dates"); the same app
changes in place. They come back an hour later; the app is still there.

That is the whole product. Everything below exists to make those four
sentences true, and nothing is added that the demo doesn't show.

## 2. Where things live

One repository ([agents-platform](../../README.md)), split so any product can be
moved out later without a rewrite.

```
agents-platform/
  api/ harness/ store/ sandbox/ tools/ ui/   the platform: generic, knows no product
  apps/builder/                          a product: a prompt + an agent definition
  apps/<next>/                               SRE agent, equity research, ... later
  examples/month_end_close/                  the existing eval example
```

The rule that keeps it splittable: **a product never imports platform code.** It
talks to the platform only through the public API, the way
[create_agent.py](create_agent.py) does (one `POST /v1/agents`). Moving
`apps/builder/` to its own repo is then a `git mv` plus a base URL.

The platform learns nothing about Builder. What it gained is generic: an
agent can choose a sandbox lifecycle
([ADR-0015](../../docs/adr/0015-a-sandbox-lifecycle-is-chosen-per-agent.md)),
and a session whose agent serves a port has a preview URL. An SRE agent would use
the default `turn` lifecycle and none of this.

## 3. Decisions

| # | Decision | Why | Status |
|---|---|---|---|
| 1 | One repo, products in `apps/`, API-only | Simplest to run and deploy; the import rule keeps a later split cheap | agreed |
| 2 | Web chat, not a CLI | It is a demo; people watch it | agreed |
| 3 | Built on Agents Platform, not from scratch | Reuses threads, events, Temporal turns, sandboxes, auth, spend caps | agreed |
| 4 | Generated apps: Vite + React, plain JS, plain CSS | Fastest install, hot reload works through the E2B proxy | agreed ("whatever is simpler") |
| 5 | ~~Frontend-only, `localStorage`~~ → **Express API + SQLite (`better-sqlite3`)** in the same box, one process on port 3000 | Data shared across browsers is a much stronger demo and closer to Lovable; the SQLite file is in the box, so the per-turn snapshot already keeps it. Security is out of scope for throwaway demo apps | agreed 2026-12-08 |
| 5a | One process: Express serves `/api/*` and runs Vite in middleware mode; `node --watch` restarts it when `server.js`/`api.js` change | Keeps one port, so `restart_preview`, the preview URL and the start command stay as they are; frontend edits hot-reload, backend edits restart by themselves | **built** |
| 5b | **Custom E2B template `builder`**: Node 22, g++/make, and a working starter app in `/home/user/app` with all packages installed | The default image can't install `better-sqlite3` (prebuilt download blocked, compile fails, probe 2026-12-08). Pre-installed packages also remove `npm install` from the first turn (~10 s and a network dependency) | **built** ([template/build.py](template/build.py), 37 s build) |
| 5c | The template is chosen per agent: `sandbox.template` | Other agents keep the default image; the platform stays product-agnostic | **built** |
| 6 | Sandbox stays alive between turns (`session` lifecycle) | The dev server must keep serving what was built; E2B pause/resume keeps processes and the URL ([ADR-0015](../../docs/adr/0015-a-sandbox-lifecycle-is-chosen-per-agent.md), checks 1–3 passed live) | agreed, **built** |
| 7 | Idle box pauses after 10 min, wakes on the next request (~0.5–0.8 s) | Pay only while someone is looking | **built** |
| 8 | The platform starts the dev server, never the agent's `bash` | A backgrounded command hangs E2B's `commands.run`; the agent gets one tool, `restart_preview` | **built** |
| 9 | Preview = the E2B URL in an iframe, in the session screen's right column | No new screen, no new service | **built** (UI) |
| 9a | Agent tools: `bash`, `write_file`, `edit_file`, `restart_preview` | Heredocs break on quoting; `edit_file` (one exact match) saves rewriting whole files on follow-ups. File tools are generic: any agent opts in by naming them in `tools`, built on `execute` alone (base64), so no new sandbox verb | **built** |
| 10 | Model: **`deepseek/deepseek-v4.1-flash`** writes the apps, for testing and the demo (`create_agent.py` default; `--model` to compare) | Same lunch-poll prompt, one run each, 2026-12-08 (OpenRouter $ per M tokens in/out): **v4.1-flash** $0.05/$0.48, ~1¢, 60 s, used the file tools, tested one-vote-per-browser with two cookie jars, most polished UI; **v4-pro** $0.30/$4.40, ~3¢, 44 s, working but terser; Haiku 5.5 $0.10/$0.50, ~1¢, 55 s, still used a heredoc; Sonnet 5.5 $2/$10, ~9¢, 38 s. One run each is a sample, not an eval | agreed 2026-12-08 |
| 11 | Showcase = agents.harshakiran.com; each product is an agent on the platform | Already deployed, already has invite keys and spend caps | agreed 2026-12-08 |
| 11a | One site, three screens: **Home** (product cards), **Console** (the platform, as today), **Builder** (`/builder`, the product screen, styled and worded after Lovable's editor, §4); each Builder screen links to the same session in the Console | The demo shows the product, then one click shows the platform underneath it: that link is the story. Console alone reads as a dev tool | **built** 2026-12-08 ([Home.tsx](../../ui/src/screens/Home.tsx), [Builder.tsx](../../ui/src/screens/Builder.tsx)); a reading-list app built end to end from the Builder screen |

Not doing (no demo value yet): publishing apps to a public URL, GitHub sync,
user accounts in generated apps, secrets, a landing page.

### The starter app the template carries

```
/home/user/app/
  package.json     react, react-dom, express, better-sqlite3; vite, @vitejs/plugin-react
                   "dev": node --watch-path=server.js --watch-path=api.js server.js
  server.js        Express + Vite middleware on :3000, opens data.db, mounts api.js; agent rarely edits
  api.js           export default (app, db) => { routes + CREATE TABLE IF NOT EXISTS }  <- agent edits
  vite.config.js   react plugin
  index.html, src/main.jsx, src/App.jsx, src/index.css                              <- agent edits
```

The agent's turn: edit `api.js` and `src/`, then check with `npx vite build`
and `curl localhost:3000/api/<route>`. No scaffolding, no `npm install`
unless it adds a package.

## 4. How it looks

One site, one UI build (`ui/`), three screens. Built 2026-12-08.

| Screen | URL | Who it is for | What it shows |
|---|---|---|---|
| Home | `agents.harshakiran.com/` | a visitor | "Agents platform" line, a card per product (from agent metadata), links to Console and Docs |
| Console | `/#/platform/agents`, `/#/platform/sessions/<id>` | an engineer | the platform as it is: agents, versions, sessions, transcript, event inspector, tokens and cost |
| Builder | `/builder`, `/builder/<project>` | a user | the Lovable-style dashboard and editor below |

Keeping the platform generic: the Builder screens are not Builder code. They
work for any agent registered with `metadata.slug = "builder"` and a `session`
sandbox that serves a port. Home cards come from each agent's `metadata`
(`product`, `blurb`, `path`), set by `create_agent.py`, so adding the SRE agent
adds a card without touching `ui/`. The server answers `/builder` and
`/builder/*` with the same single-page app as `/`.

### Builder follows Lovable's editor

Source: Lovable's docs, read 2026-12-08: [the editor map](https://docs.lovable.dev/features/projects/editor.md),
[the project chat](https://docs.lovable.dev/features/projects/chat.md),
[the preview](https://docs.lovable.dev/features/projects/preview.md) and
[the dashboard](https://docs.lovable.dev/introduction/dashboard-overview.md);
the deeper research is in `prep/ai-product-designs/lovable/` (preview.md,
sandbox.md, code-sync.md). Rule: copy Lovable's layout and words where we have
the feature behind them; never draw a control that does nothing.

**Words** (Lovable's, used as they are):

| Lovable says | Builder says / does | Notes |
|---|---|---|
| Project (not "session", not "app") | "Your projects", "Untitled project"; the console still says session | one project = one session |
| Editor: **chat panel** left, **preview** right | same split; "Hide chat panel" toggle, Ctrl/Cmd+B | |
| Project name in the top bar, click to rename | same; saves the session title | |
| **Preview** tab, **Desktop / Tablet / Mobile view** | same names; frame at full width, 768 px, 390 px | |
| Page selector: "Find page or enter path" | a path box with that placeholder; navigates the frame | we have no page list, so it only takes a path |
| **Refresh**, **Open in new tab** | same | Lovable's Shift+Refresh restarts the environment; ours is not wired |
| **Share** (preview link), **Publish** (live URL) | **Share** copies the preview link; no Publish | publishing is out of scope for the demo |
| Prompt box: "Ask Lovable…" | "Ask Builder…" | Lovable's mode picker (Build, Chat, Plan) not built: Builder is always Build |
| Stop button while working | same; the box shows "Building…" | |
| Activity cards for file edits and commands | one card of steps per reply ("Wrote app/api.js", "Checked the build", "Tested the API"); a failed step says "(failed)" | |
| "Starting live preview…" | same text while the sandbox starts | |
| **View in console** | ours: the same project in the platform | the demo's second beat |

**Not built, on purpose** (each needs a feature we do not have): History and
revert ("Revert to this version", "Undo latest edit"), the Code and Files tabs,
Publish and domains, "Worked for / Credits used" per message, "Try to fix",
"Still building? Keep building" (needs a paused-sandbox signal), preview
toolbar (select elements, edit text, annotate), Plan and Chat modes,
collaborators and comments, the sidebar with a project switcher.
Smallest next steps, by demo value: History with revert (a version per turn, as
in code-sync.md), "Worked for" per message (we have the event times), Publish.

**Look**: light and warm, unlike the console. A soft pastel background and one
large rounded prompt box on the dashboard, with example prompts as chips so the
demo never starts on a blank field. In the editor, the project name sits above
the chat and the preview controls above the preview, as in Lovable's top bar;
the app runs in a bordered frame on a grey well.

```
┌ P  Shared reading list  ▢ │ ◉ Preview │ 🖥 ▭ ▯  [ /            ]  ↻ ↗       View in console  [Share] ┐
├────────────────────────────┬────────────────────────────────────────────────────────────────────────┤
│ you: Add a search box…     │ ┌ frame ─────────────────────────────────────────────────────────────┐ │
│ ┌ ✓ Edited app/src/App.jsx │ │   Shared reading list                                              │ │
│ │ ✓ Checked the build      │ │   [ Title ] [ Author ] [Add to the list]                           │ │
│ └ ✓ Tested the API         │ │   All · To read (0)                                  Refresh       │ │
│ Added a search box above…  │ │   [ Search by title or author…                              ]      │ │
│ ( Ask Builder…          ↑ )│ └────────────────────────────────────────────────────────────────────┘ │
└────────────────────────────┴────────────────────────────────────────────────────────────────────────┘
```

The Console's own session screen, for comparison, also shows the preview
column; "Inspector" swaps back to the event inspector.

```
┌ Sessions / sesn_…  Todo app  ● Running  Builder · v1   2m  12k/3k   [Interrupt] ┐
├──────────────────────────────────────────┬──────────────────────────────────────────┤
│ You                                      │ Preview  https://3000-…e2b.app  [Reload] │
│  Build a todo list with filters…         │                              [Inspector] │
│                                          │ ┌──────────────────────────────────────┐ │
│ Builder                              │ │  Todos                               │ │
│  ▸ bash  cat > app/package.json …   0.1s │ │  [ add a todo…            ] [Add]    │ │
│  ▸ bash  cd app && npm install      9.8s │ │  ☐ buy milk                     ✕    │ │
│  ▸ restart_preview  ready on 3000   2.1s │ │  ☑ call bank                    ✕    │ │
│  ▸ bash  npx vite build             1.4s │ │  All · Active · Done                 │ │
│  Built a todo list with add, tick,       │ │                                      │ │
│  delete and filters; saved in the        │ └──────────────────────────────────────┘ │
│  browser.                                │                                          │
├──────────────────────────────────────────┤                                          │
│ [ Send a message to the agent        ] ↑ │                                          │
└──────────────────────────────────────────┴──────────────────────────────────────────┘
```

Empty states in the right column: "Starting the sandbox…" while the first turn
runs, "Nothing to preview yet" before the first message.

### A live Lovable run (2026-12-08), same prompt

Prompt: "A shared reading list: anyone can add a book with a title and author, mark it as read, and search the list." What Lovable did, to copy:

- The project opened at `lovable.dev/projects/<uuid>`: a project id in the address, nothing about sessions. Builder does the same (`/builder/proj_...`).
- The chat opened within seconds, auto-titled the project ("The Shared Bookshelf") and talked as it worked: one plain line of reasoning ("Needs shared persistence", then it set up a backend), then a live status line ("Setting up the shared reading list").
- After about a minute the preview appeared with a finished design. The app was named "Shelf", with a serif heading and a one-line tagline, warm cream background, rounded inputs, a muted terracotta button, and an empty state that says what to do ("No books yet, add the first one."). A toast narrated a late fix ("Making the read checkbox respond instantly").
- Takeaway for Builder: the gap is taste, not layout. Our system prompt should ask for a distinct name, one font pairing, a warm palette and a worded empty state, and the chat should open with a short plan line before the tool cards.

## 4a. History: versions of a project's files (built)

The code of a project lived only in an E2B snapshot, which cannot be listed, downloaded or rolled back. So the platform now keeps its own copy.

| # | Decision | Why |
|---|---|---|
| H1 | After each turn that changed files, the platform saves a **checkpoint**: a `.tar.gz` of the directory named in the agent's `sandbox.save` (`dir`, `exclude`, `after`). Stored in Postgres (`checkpoints` table, `bytea`), deduplicated by the files' names and contents | Builder's `app/` without packages is ~20 KB, so no object store is needed. No new infrastructure |
| H2 | Reads the files with the existing `execute` call (tar, base64), writes them back the same way in 60 KB chunks | No new sandbox verb; both backends work unchanged |
| H3 | API: `GET /v1/sessions/{id}/checkpoints`, `.../{seq}/download`, `POST .../{seq}/restore` | Reads are public like everything else; restore is the owner's (or admin's) |
| H4 | Revert replaces everything in the directory except `exclude`, runs `after` (Builder: `npm install`), restarts the dev server, and is itself saved as a new version ("Restored version N") | Nothing is ever lost by reverting; the database file and packages are kept as they are |
| H5 | Revert needs the live box and no running turn. If the box has stopped, it says to send a message first, as the preview does | Waking a box belongs to a turn; not worth a second path |
| H6 | Builder: a **History** button opens a panel with a version per change (what was asked, when), Download, and Revert to this version | Lovable's History / Revert |

Tested on E2B: a version of the habit tracker was 18 KB; a follow-up added a version; reverting to the first took 12 s and the dark-mode change was gone with the app still serving. Not covered: reverting a change that edited `package.json` (the `after` step reinstalls, untested live), and the database contents, which a revert does not touch.

## 4b. Publishing to Cloudflare (design, not built)

Goal: a **Publish** button, as in Lovable, that puts a project on a public address that keeps working when the sandbox is gone. Generated apps are published to Cloudflare Workers with D1 (Cloudflare's SQLite); the sandbox stays what it is, the place the app is built and previewed.

**Decisions**

| # | Decision | Why |
|---|---|---|
| P1 | Preview and published app run the same code on the same runtime: the starter becomes Hono (API) + React (Vite) on `@cloudflare/vite-plugin`, with D1 | Whatever the agent previews is what publishes. A separate "convert to Workers" step would break apps at publish time |
| P2 | The agent writes the API in `worker/index.js` and talks to the database through `c.env.DB` (D1). Tables are created idempotently on first request (`CREATE TABLE IF NOT EXISTS`) | The same code creates the schema in the sandbox's local D1 and in the published D1. No migration step |
| P3 | Publish = `vite build`, create a D1 database, `wrangler deploy`, using one Cloudflare API token of ours | The user needs no Cloudflare account. The worker is named from the project id |
| P4 | Publishing copies the code only, not the preview's data. The published app starts with an empty database | Preview data is test data. Copying it is a later option |
| P5 | The project's Publish state (address, last published time) is stored on the session's metadata | One more event type, nothing new in the platform |
| P6 | Builder is still the only place that knows any of this. The platform sees only an agent, a template and a tool | Same rule as the rest of the design |

**Checked on E2B (2026-12-08), on the existing `builder` template (Node 22)**

- Hono + `@cloudflare/vite-plugin` + a local D1 binding ran as one process on port 3000. `POST /api/visits` twice returned `{"n":1}` and `{"n":2}`, so D1 persists across requests.
- `vite dev` serves the React page from the same process, as the current starter does.
- `vite build` made `dist/client` and `dist/app` (the Worker). `wrangler deploy --dry-run` listed the `DB` binding as a D1 Database.
- Install took 44 s with only `registry.npmjs.org` allowed, so the box needs no other host for local development. A harmless warning appears at start: it cannot fetch Cloudflare's request metadata.
- **A real deploy worked** (with a Cloudflare API token, from the developer's machine, not the sandbox): `wrangler d1 create`, `vite build`, `wrangler deploy` took about 9 s in all and gave a public `*.workers.dev` address. The same Worker code created its table on first request in the published D1 and counted 1, 2 on two calls. The test Worker and database were deleted afterwards (the address then answers 404).
- Not checked: Vite hot reload after a sandbox pause and resume, and how well DeepSeek writes Hono + D1 compared with Express + better-sqlite3.

**Where publishing runs.** On the server, as a Builder service step, never in the sandbox: the platform holds the Cloudflare token, and the sandbox has no network route to Cloudflare. It needs the project's files (taken from the sandbox's snapshot or a `bash` read), then runs the same three commands as above. Open choice: shell out to `wrangler` (quick to build; the server image needs Node) or call Cloudflare's REST API directly (cleaner in a service, more code).

**What changes**

- The template (`template/starter`, `build.py`): Hono, D1, the Vite plugin, `wrangler`.
- `system_prompt.md`: the Workers rules, no Node-only APIs and no local files, `c.env.DB` instead of `db`.
- `START` stays one process on port 3000.
- A `publish` tool or button path: build, create D1, deploy, return the address.

**Open before building:** check Cloudflare's free-plan limits on Workers and D1 databases per account, since every published project is one of each; decide whether anonymous or guest accounts may publish; and decide what happens to a published app when its project is deleted.

## 5. One turn, end to end

1. The user's message is an event; Temporal runs a turn for the thread (unchanged).
2. `start_sandbox`: if the session has a kept box, reconnect (waking it if
   paused); if it is gone, start a new one from the last file snapshot and run
   the agent's start command so the old app serves again.
3. The agent loops: `bash` to write files and install, `restart_preview` once
   after scaffolding. Vite hot-reloads the iframe on every file write.
4. Before replying, the agent runs `vite build`; a failing build is not a
   finished turn (system prompt rule).
5. `close_sandbox`: snapshot the files (durable copy), leave the box running,
   set it to pause after 10 idle minutes.
6. The UI reloads the iframe when the turn ends.

Deleting the session kills the box and drops the snapshot.

## 6. What is left, in order

1. **Live end-to-end run** on E2B (todo app, then a follow-up change, then a
   resume after pause). First turn **passed** 2026-12-08: todo app built,
   served and shown in the preview in 41.6 s, 11k/2.6k tokens, build green.
   Follow-up after the box had paused **passed**: same box, same URL, change
   made in 19 s. File tools **passed** in a new session (pomodoro: 6
   `write_file`, 1 `edit_file`, build green, 47.8 s). Seen: the v1 follow-up
   skipped the build check; v2's prompt was followed.
   **Template + backend passed** (agent v3, lunch poll): first box from
   `builder`, Express + SQLite API built and curl-tested by the agent in
   38 s with no `npm install`; an option added from outside through the public
   URL showed in the preview, so data is shared. Seen: the agent wrote files
   with heredocs despite the prompt (the pomodoro run used `write_file`). Runs on an isolated worker and
   API (Temporal namespace `appbuilder`, port 8090) so the running services
   are untouched. Test boxes are killed afterwards.
2. Fix whatever that run shows (likely suspects in §7).
3. Deploy to agents.harshakiran.com: worker env gets `PLATFORM_SANDBOX=e2b` and
   `PLATFORM_SANDBOX_HOSTS=registry.npmjs.org`; run `create_agent.py` once.
4. Record a 60-second demo.

After the demo works, and only if wanted: a cleanup job for abandoned boxes,
and the eval harness (30–50 build prompts, graded by build + smoke test) that
closes the evals gap.

## 7. Risks

| Risk | What happens | Plan |
|---|---|---|
| Hot reload websocket through the E2B proxy after a resume is unverified | Edits don't show until Reload | The e2e run checks it; Reload button and the end-of-turn reload cover it |
| Preview URLs are public on this E2B account | Anyone with the URL sees the generated app | Acceptable for a demo of todo apps; a token-checking proxy is ADR-0015 decision 7, deferred |
| Abandoned paused boxes are kept indefinitely | Storage cost creeps | Delete kills the box; a reaper comes later (ADR-0015 open check 4) |
| E2B Hobby caps continuous runtime at 1 h | A long-open session's box is stopped | Pause resets the clock; a lost box restarts from the snapshot (built and tested) |
| `npm install` from a cold box takes ~10 s | Slow first turn | Fine for a demo; a pre-built E2B template is the fix if it matters |
