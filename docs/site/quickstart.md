# Quickstart

Run your first agent in five minutes: create an agent, start a session, send it a task and watch the events stream back.

## Before you start

Reading is open: anyone can list agents and read sessions without signing in. Writing (creating agents, starting sessions, sending messages) needs a credential, and there are two:

- **A Google sign-in**, in the browser. Every new account gets **$1 of model usage**, with no card and no invite. This is what the web apps use. The login is an `HttpOnly` cookie, so it works inside the app and cannot be copied into a terminal.
- **An API key**, for code and terminals. Keys are not self-serve: the platform's admin creates one for a named person, and it is shown once. If you do not have one, you can still read everything below with `GET`, and use the apps in the browser.

```bash
export PLATFORM=https://agents.harshakiran.com
export TOKEN=plat_...        # an API key from the admin; only needed for writes
```

> **Try it without a key.** `curl $PLATFORM/v1/agents` lists every public agent, and reads such as `GET /v1/sessions/{id}/events` work without signing in.

## 1. Create an agent

An agent is a saved configuration: a model, a system prompt and the tools it may use. It does nothing until you start a session on it.

```bash
curl -s $PLATFORM/v1/agents \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Data analyst",
    "model": "anthropic/claude-sonnet-5.5",
    "system": "You analyse data with Python. Show your working.",
    "tools": ["write_file", "edit_file"]
  }'
```

```json
{
  "id": "agent_ce78b853222f4eb19d9416",
  "name": "Data analyst",
  "version": 1,
  "model": { "id": "anthropic/claude-sonnet-5.5" },
  "tools": ["write_file", "edit_file"],
  "visibility": "public",
  …
}
```

Every agent can run shell commands with `bash`. `write_file` and `edit_file` are opt-in. Models are [OpenRouter](https://openrouter.ai/models) ids.

## 2. Start a session with a task

A session is one run of an agent, with its own conversation and its own sandbox. Pass `initial_events` to start working immediately.

```bash
curl -s $PLATFORM/v1/sessions \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "agent": "agent_ce78b853222f4eb19d9416",
    "budget": { "type": "limit", "max_list_cost": { "amount": "50", "currency": "USD" } },
    "initial_events": [{
      "type": "user.message",
      "content": [{ "type": "text", "text": "Generate 1,000 random dice rolls and plot the distribution." }]
    }]
  }'
```

```json
{ "id": "sesn_895f40caf6ca4151bbf698", "status": "running", "agent_id": "agent_ce78b853222f4eb19d9416", … }
```

The `budget` is in cents: this session stops itself after spending $0.50.

## 3. Stream the events

Everything the agent does is appended to the session's event log. Tail it over Server-Sent Events:

```bash
curl -N $PLATFORM/v1/sessions/sesn_895f40caf6ca4151bbf698/events/stream
```

```text
event: agent.message
data: {"id":"sevt_…","type":"agent.message","content":[{"type":"text","text":"I'll write a script…"}]}

event: agent.tool_use
data: {"id":"sevt_…","type":"agent.tool_use","name":"bash","input":{"command":"python roll.py"}}

event: agent.tool_result
data: {"id":"sevt_…","type":"agent.tool_result","tool_use_id":"sevt_…","is_error":false,"content":[…]}

event: session.status_idle
data: {"id":"sevt_…","type":"session.status_idle","stop_reason":{"type":"end_turn"}}
```

`session.status_idle` means the turn is over. Its `stop_reason` says why.

## 4. Reply, or interrupt

Send more events to the same session. They are queued and applied in order, so you can redirect a running agent in one call:

```bash
curl -s $PLATFORM/v1/sessions/sesn_895f40caf6ca4151bbf698/events \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"events": [
    { "type": "user.interrupt" },
    { "type": "user.message", "content": [{ "type": "text", "text": "Use 10,000 rolls instead." }] }
  ]}'
```

The API answers `202 Accepted`: the events are stored, and the agent picks them up next. Files the agent wrote in the first turn are still there.

## Next steps

- [Agents and sessions](concepts.md): versions, overrides, turns and stop reasons.
- [Events and streaming](events.md): every event type and how to read the log.
- [Sandboxes](sandboxes.md): where commands run, and how to keep an app running between turns.
- [API reference](api.md): every endpoint.
