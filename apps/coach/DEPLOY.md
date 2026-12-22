# Career Coach: deploy to agents.harshakiran.com/coach

What this is: the approved mock (Home, Talk, Note, History, onboarding) as a real web app.
Voice runs in the browser (speech recognition + speech synthesis). The coach's brain and
memory are the published Aramb agent "Career Coach" (id f01e1094-bc8e-4d45-8b56-5cc3f4a59e54),
reached server-side with Aramb's Node SDK (@aramb-ai/sdk). The API key never reaches a browser.

Files here:
- `apps/coach/` the app: `server.js` (Express relay + JSON store), `public/index.html` (UI),
  `mock-coach.js` (fake coach for local runs), `Dockerfile`, `package.json` + lock.
- `0001-add-career-coach.patch` one commit against Harsha-Kiran-Boyapati/agents-platform
  (GitHub HEAD as of 2026-12-22): adds `apps/coach/`, a `coach` service in
  `docker-compose.yml`, and a `/coach*` route in `deploy/Caddyfile`.
- `agents-platform-hosting.patch` just the compose + Caddyfile part, for reading.

## Steps for the session on harsha's Mac (in ~/practice/agents-platform)

1. Check the checkout first: `git status`, `git log -1`. The patch was made against the
   GitHub HEAD. If the local Caddyfile or docker-compose.yml differ, apply by hand:
   a `coach` service (build ./apps/coach, env ARAMB_API_KEY + COACH_AGENT_ID, volume
   coach_data:/data, port 127.0.0.1:3100:3000) and a Caddy `handle /coach*` ->
   `coach:3000` with `flush_interval -1`, placed before the catch-all to `api:8080`.
2. Check how agents.harshakiran.com is actually deployed today. `deploy/deploy.sh` in the repo
   ships `git archive` over ssh to /opt/agents-platform and runs
   `docker compose --profile prod up -d --build`. harsha described it as a fly.io VM; if it is
   a fly app (fly.toml) instead, add coach the way that setup runs extra services.
3. Apply: `git am /path/to/0001-add-career-coach.patch` (or copy `apps/coach/` and edit the
   two files), then commit. deploy.sh only ships committed code.
4. Secret: add `ARAMB_API_KEY=...` to the server's `.env` (next to the other secrets, not in git).
   harsha creates the key in console.aramb.ai > API keys.
5. Deploy: `deploy/deploy.sh`. Then check `https://agents.harshakiran.com/coach/healthz`
   (expects `{"ok":true,"mock":false}`) and open `https://agents.harshakiran.com/coach/`.

## Try it locally without Aramb

    cd apps/coach && npm install && COACH_MOCK=1 node server.js
    open http://localhost:3000/coach/

With a key instead: `ARAMB_API_KEY=... node server.js`.

## What works / what doesn't yet

- Voice: Chrome, Edge and Safari (desktop and iPhone) can listen. Firefox can't, so the app
  falls back to typing there. The coach's voice is the browser's built-in voice, not the
  Orion voice set in Aramb: Aramb's public SDK is text only and has no voice API for outside apps.
- Tap the orb to interrupt the coach. Mute stops listening. End writes the 3-line note and
  to-dos (asked of the agent as JSON at the end of the call), and "Add to my list" puts them on Home.
- No accounts yet: each browser gets its own id in localStorage. Data is in /data/coach.json.
- Resume upload from the mock isn't built; onboarding asks for a name and the 5 questions out loud,
  and passes the answers to the coach on the first call so it remembers them.
- Every message spends Aramb credits from harsha's workspace. Cap: 60 messages per person per
  hour (COACH_MAX_TURNS_PER_HOUR). There is no overall cap beyond Aramb's credit balance.
