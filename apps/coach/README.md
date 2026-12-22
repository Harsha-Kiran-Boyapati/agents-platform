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
- Voice: a live conversation with **Gemini Live** (`google/gemini-3.8-live`) through
  OpenRouter's realtime API, using the platform's existing `OPENROUTER_API_KEY`. The browser
  streams mic audio to the coach's relay (`/coach/api/live`, a WebSocket); the relay holds the
  key, opens the OpenRouter session with the coach's prompt, the person's memory and three
  tools (`save_profile`, `save_todo`, `save_session_note`), runs those tools on the server and
  streams the voice back. You can interrupt it. Typing is the fallback (keyboard button, or no mic).
  The first session is the onboarding, spoken: name and the five questions.
- If the realtime session ends before the coach writes its note, the platform agent writes
  it from what the coach said. With `COACH_LIVE=0` (or no OpenRouter key) the older browser
  voice path is used.
- The voice code is `apps/voice`, shared with the voice logger: `live.js` (browser) and
  `realtime-relay.js` (server) for live voice; `voice.js` + `tts.js` for the browser fallback.

## Deploy (on the Mac, in ~/practice/agents-platform)

1. Check this branch against the local checkout (`git status`, `git log -1`); it was made on
   GitHub main at f0b72b5. Merge or cherry-pick it, then commit: deploy.sh ships committed code.
2. Check how the server is deployed today. `deploy/deploy.sh` ships `git archive` over ssh to
   /opt/agents-platform and runs `docker compose --profile prod up -d --build`. If the server
   is a fly.io app instead, add the coach service the way that setup runs services.
3. No new secret is needed: the coach uses `PLATFORM_API_TOKEN` and `OPENROUTER_API_KEY`
   from the server's `.env`. The OpenRouter account needs realtime (alpha) access and about
   $1 of balance per concurrent call (it holds $0.50 per session).
   Your local deploy branch (2ceeccb) has fixes that are not on GitHub (name box, mic errors).
   This version replaces the voice layer, so merge by hand: keep this branch's apps/voice and
   app.js voice code, and carry over any other fixes.
4. `deploy/deploy.sh`, then check `https://agents.harshakiran.com/coach/healthz` and open
   `https://agents.harshakiran.com/coach/`.

## Run and test locally

    cd apps/coach && npm install
    COACH_MOCK=1 node server.js            # fake coach, open http://localhost:3000/coach/
    PLATFORM_URL=http://127.0.0.1:8080 PLATFORM_API_TOKEN=... node server.js   # real platform
    node test/flow.test.js                 # end to end against a stand-in platform API
    node test/live.test.js                 # live voice path against a stand-in realtime API

## Known limits

- OpenRouter realtime is an alpha: it can change. Sessions end after 5 minutes with no
  activity and are capped at about 30 minutes. Only the Global data region. Gemini Live there
  doesn't send what the person said as text, so captions show the coach's words only.
- Browsers need one tap before the mic and sound work, so "Start" / "Talk" is one tap.
- Cost (OpenRouter's Gemini 3.8 Live price): about $3 per million audio tokens in and $12 out;
  a short spoken reply is a fraction of a cent.
- No accounts: each browser keeps its own id. No resume upload yet.
- Every message is a model call billed to the platform's OpenRouter key. Cap: 60 messages per
  person per hour (`COACH_MAX_TURNS_PER_HOUR`).
