# Verified against the live API

Everything here was observed, not inferred. Probe script:
`/tmp/claude-501/probe/probe.py`, run 2026-09-24 against
`managed-agents-2026-04-01` with `claude-haiku-4-5`.

| session | what it tested | cost |
|---|---|---|
| `sesn_016DxggQ…` (pre-existing) | baseline turn shape; `session.updated` | 9¢ (already spent) |
| `sesn_013bm8Hck…` | two `initial_events`, mid-run steering, interrupt | ~2¢ |
| `sesn_01ChiYAqx…` | the gate: `requires_action`, partial resolve, deny | 0¢ |
| `sesn_01NB4xQ7C…` | multiagent delegation, cross-thread ordering | 2¢ |

Agents and environments cost nothing to create — only sessions run a model.

## 1. A turn is not a bracket. There is no turn.

The finding that changed the schema. **Two `user.message` events can land
inside one `status_running … status_idle` period**, with no idle between.

Two initial events, one bracket:

```
 0  session.status_running
 2  user.message           "run: echo one"
 5  agent.tool_use  ...  9  agent.message
11  user.message           "run: echo two"      <- no idle before it
...
22  session.status_idle    {"type":"end_turn"}
```

A steering message sent mid-run behaves identically — it is queued and
applied at the next safe point (right after the in-flight `tool_result`),
never forcing a boundary:

```
28  agent.tool_use   bash    (sleep 12)
30  agent.tool_result        …47.152
31  user.message             …47.188   <- absorbed, still running
38  session.status_idle
```

That session ended with **4 running periods, 3 idles, 6 user messages.**
No definition of "turn" survives that. `turn_id` is therefore not a
column, and the projections derive nothing from a bracket.

**And a running period can contain zero model requests.** Resolving one
of two pending confirmations produced a complete `running → idle` cycle
with no span and no message — just a transition to re-publish the
remaining worklist:

```
  running@0 ..idle@10 : model_requests=1  user_msgs=1
  running@12..idle@16 : model_requests=0  user_msgs=0
  running@18..idle@27 : model_requests=1  user_msgs=0
```

## 2. `processed_at` is a total order, even across concurrent threads

In the multiagent session the coordinator and its child interleave on one
stream, and the timestamps are still strictly non-decreasing — verified
by sorting: `processed_at == sorted(processed_at)` is **True**, with 1µs
increments doing the tie-breaking.

That is the whole job `seq` was invented for, so `seq` is gone. Ordering
is `ORDER BY processed_at`, exactly as the platform does it and as its
own list endpoint defaults to.

## 3. The gate

`requires_action` carries every pending call, on **both** the thread and
the session idle events:

```
 5  agent.tool_use       sevt_01QcXG…      two parallel bash calls
 6  agent.tool_use       sevt_01KFfM…
 8  session.thread_status_idle  {"type":"requires_action",
                                 "event_ids":["sevt_01QcXG…","sevt_01KFfM…"]}
10  session.status_idle         (same stop_reason)
```

Answering one re-emits idle with the remainder — a **worklist**, exactly
as documented:

```
11  user.tool_confirmation      allow sevt_01QcXG…
14  session.thread_status_idle  {"type":"requires_action",
                                 "event_ids":["sevt_01KFfM…"]}
```

**A denied call still produces a `tool_result`.** The agent is told, in
words, including the `deny_message`:

```json
{"tool_use_id":"sevt_01KFfM…","is_error":true,
 "content":[{"type":"text",
   "text":"Permission to use bash has been rejected. Rejection message: not allowed"}]}
```

This is worth noting twice, because `RUNTIME.md` proposes exactly this
shape for closing a tool call orphaned by a crash. The platform already
treats "this tool did not run, here is why" as a normal error result
rather than a hole in the transcript.

## 4. Parallel tool calls are N events, not one

Two `agent.tool_use` produce **two** `agent.tool_result` events, paired by
`tool_use_id`, each with its own `is_error`. They arrive as a *run* —
`use, use, … result, result` — never as interleaved pairs.

The wire requires the opposite: all of a batch's results in **one** user
message as N content blocks. So `to_messages()` regroups.

**Do not group by span boundaries.** The placement of `agent.tool_use`
relative to `span.model_request_end` is not stable — before it in the
gate session, after it in the weather session, and `agent.message` lands
on either side too. The stable key is the run of `tool_use` events from
one model request; results are then collected by id.

## 5. Multiagent

Cross-posting is real and selective. On the primary stream:

```
 6  session.thread_created          thr=…m8Jx4x  agent=probe
 7  agent.thread_message_sent
 9  session.thread_status_running   thr=…m8Jx4x
12  session.thread_status_idle      thr=…1Mugbj  (the coordinator, while the child runs)
14  agent.thread_message_received
16  session.thread_status_idle      thr=…m8Jx4x
```

- Child **lifecycle** and **messages** cross-post to the primary stream.
- Child **tool events do not** — the child ran a command and no
  `agent.tool_use` appears here at all. That is the context isolation,
  visible in the log.
- The coordinator **goes idle while its child runs** (event 12), then
  wakes on `thread_message_received`. So a thread idling is not the
  session idling.

`GET /threads` confirms the shape: the primary has
`parent_thread_id: null`, the child points at it, and each carries its
own resolved agent.

## 6. `session.usage` follows *thread* idles, not session idles

In the multiagent session it fired after the child's idle with no
session-level idle anywhere near:

```
16  session.thread_status_idle   thr=m8Jx4x
17  session.usage                            <- no session.status_idle here
21  session.thread_status_idle   thr=1Mugbj
22  session.usage
23  session.status_idle
```

Earlier I wrote "once per turn". It is once per thread idle.

## 7. `session.updated`, and interrupts

A title change emits it, carrying only what changed — and costs nothing,
since no model runs:

```json
{"id":"sevt_011CfMvM…","type":"session.updated","title":"probe-renamed",
 "agent":null,"budget":null,"metadata":{}}
```

Note `metadata` comes back as `{}` rather than `null` when unchanged.

Interrupts behave as documented: the interrupted period ends with
`stop_reason {"type":"end_turn"}` — no interrupt-specific reason — and
the follow-up message starts a fresh running period.

## 8. How the console renders it — a third projection

Read from the Claude Console's own session page for `sesn_016DxggQ…`.
Worth recording because it solves the problem §1 creates: if there is no
turn, what is a transcript grouped by?

**By speaker, with gap markers.** Alternating `User` / `<Agent name>`
blocks, each stamped with the time of its first event. Between activity
periods the console inserts a divider — `12:26 (1m 11s)` — so an idle gap
is *shown* rather than papered over. That is how "no turns" is made
legible: you render the gaps instead of pretending the exchange is
atomic.

Other rendering decisions worth copying:

- **`agent.thinking` becomes "Thought for 1.3s"** — a duration computed
  to the next event, no content. Exactly what the contract says it is:
  a progress signal.
- **Tool calls are cards inside the agent's block**: name, input summary,
  duration, and `↑5.5k ↓131` token deltas. Parallel calls stack as two
  cards — the N-events shape from §4, rendered as N.
- **Token counts attach to the model request that produced them**, from
  `span.model_request_end.model_usage`, shown at the end of each block.
- **Every element has a "Select event" affordance.** The transcript is a
  projection with back-links to the underlying events, not a separate
  record.
- **Two views of one log, side by side:** the panel has a `Session` tab
  *and* a raw `Events` tab, plus `Tools`, `Resources`, `Threads`. A
  transcript and an event list are the same data, projected twice.
- The header renders `stats` and `usage` directly — wall-clock vs active
  duration, cache read / creation / uncached / output split, cost against
  budget — and plots cumulative `list_cost` over time from the
  `session.usage` events.

So the projection set is really three, not two:

```
to_messages(events)    -> what the model sees
to_trace(events)       -> what an operator debugs
to_transcript(events)  -> what a person reads
```

The third is the one a product like Lovable renders, and it needs no
turn concept — only speaker changes and time gaps.

Incidentally the session title in the console reads `probe-renamed`,
which is §7's write showing up in the UI.

## Still unverified

- `session.error` and `status_rescheduling`: no cheap way to force a
  transient failure. Treated as inferred.
- Compaction (`agent.thread_context_compacted`): needs a session long
  enough to overflow a context window.
- Whether `sesn_` ids are k-sortable. Event ids are **not** — checked
  across 45 events, lexicographic order ≠ chronological.
