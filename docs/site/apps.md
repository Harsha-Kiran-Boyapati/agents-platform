# Apps on the platform

The platform is a runtime, not a product. Apps are built on top of it, through the same public API you use. Each one is an agent definition plus a user interface, and the platform knows nothing about either.

## Builder

[Builder](/builder) turns a chat into a working web app. Describe what you want and an agent builds it in a sandbox while you watch, with a live preview beside the conversation. Keep talking to change it.

What you get is a real full-stack app: a React front end built with Vite, an Express API and a SQLite database, served by one Node process.

### How Builder uses the platform

Builder is one agent definition. Every Builder feature maps to a platform feature:

| Builder feature | platform feature |
|---|---|
| A project | A [session](concepts.md#sessions) on the Builder agent. |
| The chat | `user.message` events in, the [event stream](events.md#streaming) out. |
| The live preview | A [`session` sandbox](sandboxes.md#session-an-app-that-stays-up) that keeps the dev server running, and `GET /v1/sessions/{id}/preview` for its URL. |
| History: revert and download | [Versions](sandboxes.md#versions) of the `app/` folder, one per turn that changed it. |
| The Code tab | `GET /v1/sessions/{id}/workspace`: the newest version's files. |
| Editing files | The `write_file` and `edit_file` tools. |
| A card on the home page | `metadata.product` on the agent. |

### The agent definition

This is, abridged, the live definition of Builder's agent. It is all of Builder's server side:

```json
{
  "name": "Builder",
  "model": "deepseek/deepseek-v4.1-flash",
  "system": "You build small web apps…",
  "tools": ["write_file", "edit_file"],
  "sandbox": {
    "lifecycle": "session",
    "template": "builder",
    "start": "cd app && exec npm run dev > ../preview.log 2>&1",
    "port": 3000,
    "idle_seconds": 600,
    "save": {
      "dir": "app",
      "exclude": ["node_modules", "dist", "data.db", "data.db-shm", "data.db-wal", ".vite"],
      "after": "cd app && npm install --no-audit --no-fund > /dev/null 2>&1; true"
    }
  },
  "metadata": {
    "product": "Builder",
    "path": "/builder",
    "blurb": "Describe a small web app. It's built with a real backend and database in a sandbox while you watch, and you can keep changing it."
  }
}
```

- **`template: "builder"`** is a sandbox image with Node 22 and a starter app whose packages are already installed, so the first preview appears in seconds.
- **`start`** runs the starter app's dev server. The platform reruns it whenever it starts a box for the session, so a project you return to tomorrow comes back by itself.
- **`save`** keeps every version of `app/`, leaving out what can be rebuilt. `after` reinstalls packages when you revert.
- **`idle_seconds: 600`** pauses the box ten minutes after you stop looking at it. Visiting the preview wakes it.

A typical build costs around a cent of model usage.

### One turn of Builder

1. You type "add a dark mode toggle". Builder posts it as a `user.message`.
2. The agent reads the code with `bash`, then changes it with `edit_file`.
3. The dev server reloads, and the preview updates while the agent is still working.
4. The turn ends. The platform saves a version of `app/`, labelled with your message, and History shows it.

## Build your own app

An app is an agent with the right sandbox, and a client that talks to `/v1`. To build one:

1. **Decide what the box keeps.** For a one-off task, keep the default `turn` lifecycle. For anything that serves something, use `session` with a `start` command and a `port`.
2. **Write the system prompt.** Tell the agent where the app lives, how to check its work, and that the dev server is already running.
3. **Register the agent** with `POST /v1/agents`, which needs a credential. Agents the admin owns and tags with `metadata.product` are also listed on the home page, and any signed-in person can start a session on them.
4. **Build the client.** Create a session per project, send messages as events, render the stream, and embed `/preview` in an iframe.

Sessions on a listed product belong to, and are charged to, the person using it, not the admin who registered it.

## Month-end close

The other kind of app is a job: a task that runs, finishes and gets graded. **Month-end close** (`examples/month_end_close` in the repository) has an agent reconcile a month of a made-up company's books.

- **Input:** a bank feed of 85 rows, a Stripe payout report, a general ledger and a chart of accounts, all in the first message.
- **Work:** the agent uses `bash` and Python in a default `turn` sandbox, so every run starts clean and runs can be compared.
- **A person in the loop:** the agent is told never to guess. It asks about the one payment that only a person can explain, and a script answers as the accountant would.
- **Grading:** the data has eight planted problems, including a duplicate booking, a cut-off error and a missing bank fee. A scorer reads the agent's final JSON and checks which ones it found and fixed.

Graded runs on the live platform, one per model, took about three to six minutes and cost 3 to 18 cents.
