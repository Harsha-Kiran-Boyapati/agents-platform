---
status: accepted — built 2026-12-08
---

# A sandbox lifecycle is chosen per agent

**As built (2026-12-08)**, three details differ from the decision below: an agent
names one `port`, not a list; the preview is E2B's own public URL rather than a route
of ours (decision 7); and there is no reaper or paused retention yet (decision 8),
so a kept box lives until its session is deleted, which kills it. Open checks 4 and 5 below are still open.

ADR-0012 made one lifecycle the only lifecycle: a fresh instance per turn,
seeded from a filesystem snapshot and killed at the end. That is right for the
agents built so far and wrong for one that serves what it built. An agent that
builds a web app has to keep a dev server answering on a port between turns, so
a person can look at the app while the agent is idle. A box that dies at the
end of every turn cannot do that, and a new box each turn means a new sandbox
id, and on E2B a new public URL, every turn.

So the lifecycle becomes a property of the **agent**, frozen into
`agent_snapshot` with the rest of its config, instead of a property of the
platform.

## Two lifecycles, not more

| lifecycle | who uses it | between turns |
|---|---|---|
| `turn` (today, the default) | eval suites, analysis such as month-end close or equity research, on-call triage | nothing runs; the filesystem snapshot is the only state |
| `session` | an app-building agent with a preview | the instance is kept, and pauses itself when idle |

Eval suites stay on `turn` deliberately: a fresh box per turn is what makes two
runs comparable, and grading must never depend on what a previous turn left
running.

On-call triage is **not** a third lifecycle. What it needs (an allow-listed
network, read-only credentials) is policy, and `SANDBOX.md` already separates
boundary, policy and lifecycle as three questions. This ADR answers only the
lifecycle one. A third value waits for an agent that needs it.

## What E2B already gives us, from its docs (read 2026-12-07)

The `session` lifecycle is mostly configuration of E2B, not code of ours.

- **Pause keeps memory and processes.** Pause "saves both the filesystem and
  memory", including running processes. About 4 seconds per GiB of RAM to
  pause, about 1 second to resume.
  ([persistence](https://docs.e2b.dev/sandbox/persistence))
- **Idle pause and wake on visit.** `lifecycle={"on_timeout": "pause",
  "auto_resume": True}` pauses the box when its timeout expires and resumes it
  on an SDK call **or an HTTP request to its URL**. Auto-resume requires a
  memory-keeping pause. ([lifecycle](https://docs.e2b.dev/sandbox/lifecycle),
  [auto-resume](https://docs.e2b.dev/sandbox/auto-resume))
- **The timeout is idleness only if we make it so.** Running commands, file I/O
  and URL requests do **not** reset a running box's timeout; `set_timeout` and
  `connect(id, timeout=...)` do. (auto-resume, persistence)
- **Connections drop on pause.** A paused server is unreachable and clients are
  disconnected; after resume they reconnect. A dev server's hot-reload socket
  will drop and must reconnect. (persistence)
- **Public URL.** `get_host(port)` returns a host whose leftmost label is the
  port, e.g. `3000-<id>.e2b.app`. That the rest is the sandbox id is inferred
  from the docs' examples, not stated. A box created from a snapshot is a new
  sandbox and should be assumed to have a new URL.
  ([public URL](https://docs.e2b.dev/network/public-url))
- **Private by default for new projects.** Since 2026-10-30, new E2B projects
  default to private traffic: a request needs the `e2b-traffic-access-token`
  header or gets 403. `allow_public_traffic` overrides it per sandbox.
  ([restrict public access](https://docs.e2b.dev/network/restrict-public-access))
- **Limits.** Continuous runtime without a pause: 1 hour on Hobby, 24 hours on
  Pro; a pause resets it. Paused boxes do not count toward the concurrency
  limit (10 on Hobby, 100 on Pro) and incur no compute charge; storage cost
  for a paused box is not stated. Paused boxes are kept **indefinitely** unless
  a paused retention is set. ([billing](https://docs.e2b.dev/billing),
  [sandbox lifetime](https://docs.e2b.dev/faq/sandbox-lifetime))
- **`keep_memory` is deprecated.** `keep_memory=False` now means
  `mode="filesystem"`. `e2b.py`'s `LIFECYCLE` still uses the old key.

## Decision

1. **The agent definition names its lifecycle**: `sandbox: {lifecycle: "turn" |
   "session", ports: [...], idle_seconds: N}`. Absent means `turn`, so every
   existing agent is unchanged.
2. **The handle stays the durable state, for both lifecycles.** ADR-0011 still
   holds: the state of a sandbox is its filesystem. Every `session` turn still
   ends with a filesystem snapshot and a new handle, so losing the box never
   loses files.
3. **The kept instance is a cache, and it lives on the session row.** A
   nullable `sandbox_instance` column, set only for `session` lifecycles. This
   reverses ADR-0012 for that lifecycle only, and the reason is the URL: the
   instance must outlive the workflow that started it, and workflow state does
   not. A missing or dead instance is not an error: start a new one from the
   handle, as `turn` already does.
4. **A `session` turn ends by keeping, not closing.** Snapshot the filesystem,
   store the handle, then `set_timeout(idle_seconds)` with
   `on_timeout: pause` and `auto_resume: True`. Visiting the preview wakes it;
   nobody visiting lets it pause and stop costing compute.
5. **A `session` turn starts by reconnecting.** `connect(instance)` resumes a
   paused box. If that fails, start from the handle, start the dev server again,
   and append an event with the new URL so the UI follows it.
6. **One new verb, optional:** `expose(instance, port) -> url`. E2B returns
   `get_host(port)`; `local` returns `localhost:<port>`. `turn` agents never
   call it.
7. **Traffic stays private and goes through our API.** The UI cannot add a
   header to an iframe request, so the preview is served through a route of
   ours that adds `e2b-traffic-access-token` and checks the viewer's own
   session. This is the proxy `preview.md` in the design notes describes, at
   its smallest. Turning on `allow_public_traffic` instead would leave the
   preview open to anyone holding the URL; acceptable for a throwaway demo and
   nothing else.
8. **Cleanup is explicit.** Deleting a session kills its instance. A paused
   retention is set on every `session` box so an abandoned one does not live
   forever, which the E2B default allows. ADR-0010 recorded 6322 leaked
   directories when nothing called `destroy`; this lifecycle reintroduces that
   risk, so the reaper ships with it, not after.

## Consequences

- `turn` keeps every property ADR-0012 bought: no leaks, no box found dead, no
  cross-turn contamination. Those properties are given up only by agents that
  ask for `session`, and they are given up knowingly: a process left running is
  the feature.
- The workflow's `_release` gains a branch: close for `turn`, keep for
  `session`. It still runs on every exit, including the failing one.
- A long-running dev server needs a command that returns. `execute` runs with a
  30-second limit, so the agent must start it in the background (`nohup ... &`)
  and the tool must not wait for it.
- Cost moves from "a box per turn" to "a box per active preview". The idle
  timeout is the only thing between the two, and its value is unmeasured.

## Open checks before accepting

Checks 1 to 3 were run live on 2026-12-08 (e2b 2.51.0, e2b-code-interpreter
2.10.0, default template, one sandbox, killed afterwards). The server was a
small Python HTTP server holding an in-memory request counter, not a Vite dev
server.

1. **Process survives pause and resume: passed.** Same pid, and the counter
   carried on (3 after the first pause, 5 after the idle pause), so memory was
   kept, not rebooted. Not checked: a Vite dev server, and whether a browser's
   hot-reload socket reconnects by itself.
2. **URL stable across pause and resume: passed.** `get_host(3000)` returned
   `3000-<sandbox id>.e2b.app` before the pause and after the resume.
3. **A request to a paused box resumes it: passed, both ways.** After an
   explicit `pause()` (0.41 s to pause), the next HTTP request was answered in
   0.77 s and the box was `running` again. After `set_timeout(15)` and a
   45-second wait, the box was `paused` by the timeout and the next request was
   answered in 0.50 s. Warm requests took about 0.4 s. A larger box will pause
   more slowly; the docs say about 4 s per GiB of RAM.

   Also found: this account's `traffic_access_token` is `None` and a request
   with no token was answered, so **this E2B project serves sandbox URLs
   publicly.** The private-by-default rule applies to projects created from
   2026-10-30. Decision 7 still holds, because a public URL is reachable by
   anyone holding it; it needs `allow_public_traffic: False` set explicitly.
4. The storage cost of a paused box over a week, since the docs do not state it.
5. What `idle_seconds` should be, from how long people actually look at a
   preview after a turn ends.
