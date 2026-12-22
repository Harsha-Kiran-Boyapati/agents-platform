# voice

Listen, speak and turn-taking for voice-first apps, shared by apps/coach and the voice logger.

- `voice.js` (browser, ES module, no deps): `createVoice({ ttsUrl, onState, onHeard, onTurn })`
  gives `say`, `speakStream` (speak sentences as a reply streams in), `turnDone` (then it
  listens by itself), `interrupt`, `listen`, `setMuted`, and `dictate` for long free-form
  speech (log entries, answers). Call `unlock()` inside the tap that starts talking.
- `tts.js` (Node): `createTts()` is an Express handler that turns text into speech with
  Deepgram Aura when `DEEPGRAM_API_KEY` is set. Point `ttsUrl` at it. Without a key, apps
  leave `ttsUrl` unset and the browser's own voice speaks.

Listening is the browser's speech recognition: Chrome, Edge and Safari, not Firefox.
