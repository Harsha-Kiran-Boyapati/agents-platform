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
| 11a | One site, three screens: **Home** (product cards), **Console** (the platform, as today), **Builder** (`#/build`, the product screen); each Builder screen links to the same session in the Console | The demo shows the product, then one click shows the platform underneath it: that link is the story. Console alone reads as a dev tool | **built** 2026-12-08 ([Home.tsx](../../ui/src/screens/Home.tsx), [Builder.tsx](../../ui/src/screens/Builder.tsx)); a reading-list app built end to end from the Builder screen |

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

Proposed, 2026-12-08. One site, one UI build (`ui/`), three screens:

| Screen | URL | Who it is for | What it shows | Status |
|---|---|---|---|---|
| Home | `agents.harshakiran.com/` | a visitor | "Agents platform" line, a card per product (Builder live, month-end close live, SRE and equity research "later"), links to Console and Docs | new, small |
| Console | `#/agents`, `#/sessions/<id>` | an engineer | the platform as it is: agents, versions, sessions, transcript, event inspector, tokens and cost, and the preview column | **built** |
| Builder | `#/build`, `#/build/<session>` | a user | landing: one box "What do you want to build?" and recent apps; then chat (left) with tool steps collapsed to one line, live app (right), "View in console" and "Open app" in the header | new |

Keeping the platform generic: the Builder screen is not Builder code. It is
the view for any agent with a `session` sandbox that serves a port, and it is
built from the Console's own parts (`Transcript`, `Composer`, `Preview`). Home
cards come from each agent's `metadata` (`product`, `blurb`, `status`), set by
`create_agent.py`, so adding the SRE agent adds a card without touching `ui/`.

Below: the Console's session screen as built, with the preview column.
"Inspector" swaps back to the event inspector.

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
