# Agents and sessions

Two resources do almost all the work. An **agent** is what to run. A **session** is one run of it.

## Agents

An agent is a saved configuration. It never runs by itself.

| field | what it is |
|---|---|
| `name` | Display name. Changing it does not create a version. |
| `model` | An OpenRouter model id, such as `"anthropic/claude-sonnet-5.5"`, or `{"id": …, "max_tokens": …}`. |
| `system` | The system prompt. |
| `tools` | Optional tools to add to `bash`: `"write_file"`, `"edit_file"`. |
| `permissions` | Which tools need a human's approval. See [Permissions](#permissions). |
| `sandbox` | Where and how long its commands run. See [Sandboxes](sandboxes.md). |
| `visibility` | `"public"` (default) or `"private"`. See [Access and limits](access.md). |
| `metadata` | Your own string key-values. |

### Versions

Every change to `model`, `system`, `description`, `tools`, `permissions`, `sandbox` or `metadata` creates a new, immutable **version**. An update that changes nothing creates nothing.

To avoid overwriting someone else's edit, send the version you read. If the agent has moved on, you get a `409` with the `current_version`:

```json
POST /v1/agents/agent_01JQ8Z…
{ "version": 3, "system": "You are terse." }
```

## Sessions

A session is one run of an agent. It owns a conversation (its event log) and a sandbox (its files), and keeps both until you delete it.

**A session runs the agent as it was when the session started.** Editing the agent later creates a new version but leaves running sessions alone. To change a single session instead, start it with overrides:

```json
POST /v1/sessions
{
  "agent": {
    "type": "agent_with_overrides",
    "id": "agent_01JQ8Z…",
    "model": "deepseek/deepseek-v4.1-flash"
  }
}
```

Overrides can replace `model`, `system` and `tools`. They replace; they never merge.

### Status

| status | meaning |
|---|---|
| `idle` | Waiting for input. The default for a new session. |
| `running` | A turn is in progress. |
| `terminated` | Ended by an unrecoverable error. A terminated session never runs again. |

Archive a session to make it read-only. Delete it to remove its events and files. Both require `idle`: interrupt a running session first.

## Turns

A **turn** is everything a session does between going `running` and going back to `idle`. Within a turn the agent works in **steps**: one model request, then the tool calls it asked for, run in parallel. It keeps stepping until the model stops asking for tools, or something stops it.

Every turn ends with `session.status_idle`, and its `stop_reason` tells you why:

| `stop_reason.type` | the turn ended because |
|---|---|
| `end_turn` | The model finished, or you interrupted it. |
| `requires_action` | A tool call is waiting for approval. `event_ids` lists which. |
| `budget_reached` | The session's budget, or your account's cap, is spent. Raise it and send a message to continue. |
| `max_tokens` | The model hit its output limit. |
| `max_steps_reached` | 100 steps in one turn: a runaway backstop. |

A message sent while a turn is running waits in a queue and is answered next, in order. There is no turn id: when you interrupt and redirect, the boundary between turns moves, so events are ordered but never grouped by turn.

## Permissions

`permissions` maps a tool name, or `"*"`, to a policy. The most specific entry wins; the default is `auto`.

| policy | the call |
|---|---|
| `auto` | Runs. |
| `always_ask` | Waits for approval. The turn ends with `requires_action`. |
| `always_deny` | Never runs. The agent receives an error instead. |

```json
{ "permissions": { "*": "auto", "bash": "always_ask" } }
```

Approve or deny by `tool_use_id`. Answer every id in `event_ids` and the agent resumes; answer only some and the turn ends again with the rest.

```json
POST /v1/sessions/sesn_…/events
{ "events": [{
  "type": "user.tool_confirmation",
  "tool_use_id": "sevt_01q1",
  "result": "deny",
  "deny_message": "Don't push. Open a pull request instead."
}] }
```

## Budgets and cost

Each session can carry a budget, in **cents, as a string**:

```json
{ "budget": { "type": "limit", "max_list_cost": { "amount": "250", "currency": "USD" } } }
```

The budget is checked before every model request, so it bounds spend instead of reporting it. A request already in flight can finish slightly over.

A session's `usage` reports tokens and `list_cost`: the model cost your provider charged, plus a notional runtime charge of $0.08 per running hour. Costs come from the provider's own figure for each request, never from a rate table. When the budget runs out the turn stops with `budget_reached` and the session stays usable: raise the budget and carry on.

## Context and compaction

Long sessions do not fail when the conversation outgrows the model's context window. When a request uses more than 70% of it, the platform shrinks what the model sees, cheapest first:

1. **Clear old tool results.** All but the last three are replaced with a placeholder.
2. **Summarise.** If that is not enough, a model call writes a structured summary, and the recent events are replayed after it.

Both are recorded as events. The log itself is never edited.
