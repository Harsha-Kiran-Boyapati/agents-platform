// transcribe-relay.js: server half of live speech-to-text, through OpenRouter's realtime API
// (alpha) with ElevenLabs Scribe, which only transcribes. The browser (listen.js) streams mic
// audio to this relay over our own WebSocket; the relay holds the OpenRouter key, opens the
// upstream session and sends back the words as they are heard. Nothing is spoken back.
// Used by apps/logit. Same browser audio as live.js: PCM16, 24 kHz, mono, base64.
//
//   import { attachTranscribe } from '../voice/transcribe-relay.js';
//   import * as ws from 'ws';
//   attachTranscribe(httpServer, { ws, path: '/log/api/listen', key, model: 'elevenlabs/scribe-v2-realtime',
//     async open(req, url) { ... }  // per connection: return {} to accept, throw to refuse
//   });
//
// Browser <-> relay messages (JSON):
//   up:   {t:'audio', d:<base64 PCM16 24 kHz mono>}  {t:'commit'}  {t:'end'}
//   down: {t:'ready'} {t:'partial', text} {t:'final', text} {t:'error', code, message} {t:'closed', reason}
//
// Upstream protocol: Scribe's own (OpenRouter passes it through): input_audio_chunk frames up,
// partial_transcript and committed_transcript down. With commit_strategy=vad, Scribe commits
// at each pause by itself; {t:'commit'} forces one (the person tapped stop).
// Scribe is billed per connected minute, so the upstream opens only while the browser listens,
// and closes when it stops, goes quiet too long, or reaches the time cap.
// `ws` is passed in by the app, so this shared file has no dependencies of its own to resolve.

const UPSTREAM = process.env.OPENROUTER_REALTIME_URL || 'wss://openrouter.ai/api/alpha/realtime';
const RATE = 24000;
// 100 ms of silence: a commit rides on a real chunk rather than an empty one
const SILENCE = Buffer.alloc(RATE / 10 * 2).toString('base64');

export function attachTranscribe(server, {
  ws: wsLib, path, key, model = 'elevenlabs/scribe-v2-realtime', log = console, open,
  silenceSecs = 1.2, maxSeconds = 600, idleSeconds = 90,
}) {
  const { WebSocketServer, WebSocket } = wsLib;
  const wss = new WebSocketServer({ noServer: true, maxPayload: 1 << 20 });
  server.on('upgrade', (req, socket, head) => {
    const url = new URL(req.url, 'http://x');
    if (url.pathname !== path) return;
    wss.handleUpgrade(req, socket, head, (client) => run(client, req, url).catch((err) => {
      log.error('transcribe', err.message);
      send(client, { t: 'error', code: err.code || 'refused', message: err.message });
      client.close(1011);
    }));
  });
  const send = (sock, msg) => { if (sock.readyState === WebSocket.OPEN) sock.send(JSON.stringify(msg)); };

  async function run(client, req, url) {
    await open(req, url);
    const lang = (url.searchParams.get('lang') || '').toLowerCase().match(/^[a-z]{2,3}/)?.[0];
    const q = new URLSearchParams({
      model, audio_format: `pcm_${RATE}`, commit_strategy: 'vad', vad_silence_threshold_secs: String(silenceSecs),
      ...(lang ? { language_code: lang } : {}),
    });
    const up = new WebSocket(`${UPSTREAM}?${q}`, { headers: { Authorization: `Bearer ${key}` } });
    let finished = false, ready = false, lastAudio = Date.now();
    const pending = [];          // audio that arrived before the upstream opened
    const upSend = (m) => { if (up.readyState === WebSocket.OPEN) up.send(JSON.stringify(m)); };
    const chunk = (d, commit = false) => ({ message_type: 'input_audio_chunk', audio_base_64: d, commit, sample_rate: RATE });

    const cap = setTimeout(() => finish('time limit'), maxSeconds * 1000);
    const idle = setInterval(() => { if (Date.now() - lastAudio > idleSeconds * 1000) finish('idle'); }, 5000);

    up.on('unexpected-response', (_req, res) => {
      const code = { 402: 'no_balance', 403: 'no_access', 429: 'busy', 400: 'bad_request' }[res.statusCode] || 'upstream_failed';
      send(client, { t: 'error', code, message: `realtime ${res.statusCode}` });
      finish(code);
    });
    up.on('error', (err) => log.error('transcribe upstream', err.message));
    up.on('open', () => {
      ready = true;
      for (const d of pending.splice(0)) upSend(chunk(d));
      send(client, { t: 'ready' });
    });
    up.on('message', (raw) => {
      let ev; try { ev = JSON.parse(raw.toString()); } catch { return; }
      const type = ev.message_type || ev.type;
      if (type === 'partial_transcript') send(client, { t: 'partial', text: ev.text || '' });
      else if (type === 'committed_transcript') { if ((ev.text || '').trim()) send(client, { t: 'final', text: ev.text.trim() }); }
      else if (type === 'session_started') { /* config echo */ }
      else if (/error|exceeded|limited|throttled|overflow|exhausted|unaccepted/.test(type || '')) {
        log.error('transcribe', type, ev.error || ev.message || '');
        // a pause with nothing said is not worth troubling the person about
        if (type !== 'insufficient_audio_activity' && type !== 'commit_throttled') send(client, { t: 'error', code: type, message: ev.error || ev.message || '' });
      }
    });
    up.on('close', (code, reason) => finish(reason?.toString() || `upstream closed ${code}`));

    function finish(reason) {
      if (finished) return;
      finished = true;
      clearTimeout(cap); clearInterval(idle);
      try { up.close(1000); } catch {}
      send(client, { t: 'closed', reason });
      try { client.close(1000); } catch {}
    }

    client.on('message', (raw) => {
      let m; try { m = JSON.parse(raw.toString()); } catch { return; }
      if (m.t === 'audio' && typeof m.d === 'string') {
        lastAudio = Date.now();
        if (ready) upSend(chunk(m.d)); else if (pending.length < 250) pending.push(m.d);
      } else if (m.t === 'commit') upSend(chunk(SILENCE, true));
      else if (m.t === 'end') finish('ended');
    });
    client.on('close', () => finish('browser closed'));
  }
  return wss;
}
