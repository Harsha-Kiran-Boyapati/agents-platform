// tts.js: server side of voice.js's `ttsUrl`. Turns text into speech with a hosted voice,
// so the browser can play a real voice instead of its built-in one. Optional: with no key
// set, `enabled` is false and apps leave ttsUrl unset (voice.js then uses the browser voice).
//
//   import { createTts } from '../voice/tts.js';  const tts = createTts();
//   if (tts.enabled) router.post('/tts', tts.handler);
//
// Provider: Deepgram Aura (the same family of voices Aramb uses). Env:
//   DEEPGRAM_API_KEY   turns it on
//   TTS_VOICE          default aura-2-orion-en (calm, male); e.g. aura-2-thalia-en
export function createTts({ key = process.env.DEEPGRAM_API_KEY, voice = process.env.TTS_VOICE || 'aura-2-orion-en' } = {}) {
  return {
    enabled: !!key,
    voice,
    async handler(req, res) {
      const text = String(req.body?.text || '').trim().slice(0, 1500);
      if (!text) return res.status(400).json({ error: 'empty' });
      try {
        const r = await fetch(`https://api.deepgram.com/v1/speak?model=${encodeURIComponent(voice)}&encoding=mp3`, {
          method: 'POST',
          headers: { authorization: `Token ${key}`, 'content-type': 'application/json' },
          body: JSON.stringify({ text }),
        });
        if (!r.ok) return res.status(502).json({ error: 'tts_failed', status: r.status });
        res.setHeader('Content-Type', r.headers.get('content-type') || 'audio/mpeg');
        res.setHeader('Cache-Control', 'no-store');
        res.end(Buffer.from(await r.arrayBuffer()));
      } catch {
        res.status(502).json({ error: 'tts_failed' });
      }
    },
  };
}
