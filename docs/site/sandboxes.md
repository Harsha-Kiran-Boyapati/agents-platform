# Sandboxes

Every command an agent runs executes in an isolated sandbox: a Linux machine that belongs to one session and nobody else. The model never runs anything on the platform's own servers.

## What an agent gets

| | |
|---|---|
| **Tools** | `bash` always. `write_file` and `edit_file` if the agent lists them. `restart_preview` for agents that serve an app. |
| **Files** | A working directory that persists for the life of the session. |
| **Network** | Denied, except an allow-list. By default that is the package registries `pypi.org`, `files.pythonhosted.org` and `registry.npmjs.org`. |
| **Time** | 30 seconds per command. Start anything longer in the background. |
| **Output** | 64 KiB per tool result. Longer output keeps its start and, mostly, its end, where errors usually are. |

Sandboxes run on [E2B](https://e2b.dev). A box is created the first time an agent calls a tool, so a session that only talks never starts one, and creating a session never waits on a sandbox.

## Two lifecycles

An agent chooses how long its box lives with `sandbox.lifecycle`.

| | `turn` (default) | `session` |
|---|---|---|
| **Between turns** | The box is gone. Only its files are kept. | The box stays up, and pauses itself when idle. |
| **Running processes** | Do not survive the turn. | Survive, so a dev server keeps serving. |
| **Good for** | Analysis, coding tasks, evals: every turn starts clean. | Agents that build and serve an app. |

### `turn`: a fresh machine each turn

At the end of every turn the platform snapshots the box's filesystem and throws the machine away. The next turn starts a new box from that snapshot. Files persist; processes, shell variables and environment changes do not.

This is what makes runs reproducible: nothing a previous turn left running can affect the next one, and no box is ever left behind.

### `session`: an app that stays up

A `session` agent keeps its box between turns, so the app it built stays reachable while you look at it.

```json
{
  "sandbox": {
    "lifecycle": "session",
    "template": "builder",
    "start": "cd app && exec npm run dev > ../preview.log 2>&1",
    "port": 3000,
    "idle_seconds": 600,
    "save": { "dir": "app", "exclude": ["node_modules", "dist"] }
  }
}
```

| field | |
|---|---|
| `start` | The command that serves the app. The platform runs it in the background every time it starts a box for the session. |
| `port` | Where the app listens. `GET /v1/sessions/{id}/preview` returns its public URL. |
| `idle_seconds` | How long the box waits, idle, before pausing (minimum 60, default 600). A request to its URL wakes it in about a second. |
| `template` | The image the session's first box starts from. |
| `save` | Keep a version of this directory after each turn. See [Versions](#versions). |

The files are still snapshotted after every turn. If the box is ever lost, the next message starts a new one from the last snapshot and runs `start` again, so the app comes back by itself.

This is how [Builder](/builder) works: a chat on one side, the agent's running app on the other.

## Versions

With `sandbox.save`, every turn that changes the saved directory leaves a version: an archive of that directory, labelled with the message that caused it.

| | |
|---|---|
| `GET /v1/sessions/{id}/checkpoints` | List versions, newest first. |
| `GET /v1/sessions/{id}/checkpoints/{seq}/download` | Download one as `.tar.gz`. |
| `POST /v1/sessions/{id}/checkpoints/{seq}/restore` | Put the files back as they were, then run `save.after` and restart the app. |
| `GET /v1/sessions/{id}/workspace` | The newest version, for showing a session's files. |

Restoring needs the session to be idle and its box to be up. If the box has stopped, send a message first.

## When things go wrong

| situation | what happens |
|---|---|
| A command runs past 30 seconds | The agent gets a timeout error and decides what to do. |
| The box disappears mid-turn | The command returns a `sandbox error`; the agent sees it like any failure. |
| A snapshot cannot be saved | The session keeps its previous files. That turn's changes are lost. |
| A snapshot cannot be restored | The next box starts empty. The conversation is intact. |
