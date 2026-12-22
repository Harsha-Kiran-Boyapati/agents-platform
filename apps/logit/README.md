# Log It

A captain's log you talk to, at `/log`. One continuous stream of entries, numbered 1, 2, 3...

- **One entry per spoken turn.** Tap the green seal, speak, tap it again. Or turn on "Keep going"
  and every pause writes the next entry, n things one after another.
- **What was meant, not what was heard.** The app streams the mic to the server, which transcribes
  it live through OpenRouter's realtime API (ElevenLabs Scribe, the platform's key; the shared
  apps/voice/transcribe-relay.js and listen.js), then hands what it heard to a model (OpenRouter, the platform's key) that writes down what you meant: fillers
  out, "Tuesday, no, Thursday" becomes Thursday. Only that text is stored. If the model is off or
  fails, the transcript itself is kept.
- **Open, then sealed.** The entry you are on can be redone, added to or edited in place. It seals
  when the next entry starts or after 2 quiet minutes. After that a correction is a new version and
  the earlier versions are kept. The database enforces this with triggers.
- **Plain software underneath.** Browse the whole log, plain text search over every entry, export
  as text or JSON lines, delete. None of it needs the model.
- **Rare clarifying questions.** When one thing is ambiguous and it changes what gets written down
  (an unclear "him"), the model may ask one short question under the entry, at most 5 a day. Answer,
  say it, or skip. An answer is folded in as a correction.
- **For the memory layer:** `GET /log/api/since?n=N` returns sealed entries after N, in order.

Sign-in is the platform's own: the app asks `GET /v1/me` with the same cookie, and each person's
log is theirs alone. On iPhone, open agents.harshakiran.com/log in Safari, Share, Add to Home
Screen: it runs full screen with its own icon.

## Run it locally

    cd apps/logit && npm install
    DATABASE_URL=postgres://... LOGIT_DEV_USER=me LOGIT_AI_FAKE=1 node server.js
    open http://localhost:3000/log/

`LOGIT_DEV_USER` skips the platform sign-in; `LOGIT_AI_FAKE=1` uses a stand-in for the model.
With `OPENROUTER_API_KEY` set instead, the real model writes the entries.

## Test

    TEST_DATABASE_URL=postgres://user:pass@localhost:5432/postgres npm test

The user needs CREATEDB: each run makes and drops its own database.

## Settings (env)

`LOGIT_MODEL` (default `anthropic/claude-haiku-5.5`), `LOGIT_AI=0` to turn the model off,
`LOGIT_QUESTIONS_PER_DAY` (5; 0 never asks), `LOGIT_SEAL_AFTER_MS` (120000),
`LOGIT_AI_PER_DAY` model calls per person per day (500), `LOGIT_STT_MODEL`
(`elevenlabs/scribe-v2-realtime`), `LOGIT_STT=0` to use the browser's recognition instead.

## Known limits

- Transcription is billed per connected minute (Scribe), so the server connects only while the
  mic is on and hangs up after 90 s without audio or 10 minutes in all. One device at a time.
- If the server can't transcribe (no key, `LOGIT_STT=0`, or the service refuses), the app falls
  back to the browser's own speech recognition (Chrome, Edge, Safari; not Firefox).
- Not yet: the memory layer over the log, offline capture.

## Deploy (agents.harshakiran.com)

No new secrets: it uses the server's existing `OPENROUTER_API_KEY` and Postgres, and creates its
`logit` schema on first boot. Merge or check out this branch in ~/practice/agents-platform, then
`deploy/deploy.sh` (it ships committed code only). Check `https://agents.harshakiran.com/log/healthz`
(expects `"store":"postgres"` and the model name), then open `/log/` and sign in.

This branch changes `docker-compose.yml` and `deploy/Caddyfile`, as do the `claude/career-coach` and
`memstore` branches. Whichever merges second needs its service block and Caddy `handle` added by
hand next to the others, each before the API's catch-all. Its `apps/voice` files match the coach
branch's byte for byte, plus two new ones (`listen.js`, `transcribe-relay.js`).

Home screen cards: `apps/apps.json` lists Career Coach and Log It, and `/auth/products` adds them
after the agent products (api/apps.py), so a private coach agent still gets its card. The API
image must be rebuilt for that (deploy.sh rebuilds everything).
