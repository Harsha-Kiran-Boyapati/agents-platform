# Career Coach

A voice-first career coach at `/coach`: you open it, tap once, and talk. The coach speaks,
listens, and remembers. Built from the approved mock (onboarding, Home, call, note, History).

## How it fits

- A product like Builder: it registers its own agent ("Career Coach", metadata slug `coach`)
  over the platform's public API and runs one platform session per call. The model call goes
  through the platform, so it uses the OpenRouter key the platform already has. It shows on
  the home screen as a product card linking to `/coach/`.
- Its own small Node service (`coach` in docker-compose), behind Caddy at `/coach*`.
- Memory is the app's: name, onboarding answers, a running summary, session notes and to-dos,
  one JSON document per person on the `coach_data` volume (`memory.js`). The coach gets it at
  the start of each call and writes the note and updated summary at the end. Set
  `MEMSTORE_URL`, `MEMSTORE_KEY`, `MEMSTORE_STORE_ID` to keep it in the memory store instead.
- Voice is `apps/voice` (shared with the voice logger): browser speech recognition to listen,
  and the browser's voice to speak, or Deepgram Aura when `DEEPGRAM_API_KEY` is set.

## Deploy (on the Mac, in ~/practice/agents-platform)

1. Check this branch against the local checkout (`git status`, `git log -1`); it was made on
   GitHub main at f0b72b5. Merge or cherry-pick it, then commit: deploy.sh ships committed code.
2. Check how the server is deployed today. `deploy/deploy.sh` ships `git archive` over ssh to
   /opt/agents-platform and runs `docker compose --profile prod up -d --build`. If the server
   is a fly.io app instead, add the coach service the way that setup runs services.
3. No new secret is needed: the coach uses `PLATFORM_API_TOKEN` from the server's `.env`.
   Optional: `DEEPGRAM_API_KEY` for a real voice, `COACH_MODEL` to change the model.
4. `deploy/deploy.sh`, then check `https://agents.harshakiran.com/coach/healthz` and open
   `https://agents.harshakiran.com/coach/`.

## Run and test locally

    cd apps/coach && npm install
    COACH_MOCK=1 node server.js            # fake coach, open http://localhost:3000/coach/
    PLATFORM_URL=http://127.0.0.1:8080 PLATFORM_API_TOKEN=... node server.js   # real platform
    node test/flow.test.js                 # end to end against a stand-in platform API

## Known limits

- Listening works in Chrome, Edge and Safari; Firefox falls back to typing.
- Browsers need one tap before the mic and sound work, so "Start" / "Talk" is one tap.
- Replies arrive whole from the platform (no token streaming), so the coach starts speaking
  once its reply is written.
- No accounts: each browser keeps its own id. No resume upload yet.
- Every message is a model call billed to the platform's OpenRouter key. Cap: 60 messages per
  person per hour (`COACH_MAX_TURNS_PER_HOUR`).
