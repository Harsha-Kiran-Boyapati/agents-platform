// Log It: a voice-first sequential log on agents.harshakiran.com/log.
//
// One continuous stream of entries, numbered 1, 2, 3... Each spoken entry holds what the agent
// understood (on by default); nothing heard is kept. The open entry can change in place; once
// sealed, a fix is a new version. Plain text search and export need no AI.
//
// Speech-to-text runs in the browser, so no audio reaches this server. Sign-in is the platform's
// own (Google, same cookie on the same domain): this app asks the platform who the caller is.
//
// Env:
//   DATABASE_URL         Postgres (in compose: the platform's database; the app uses schema `logit`)
//   PLATFORM_URL         default http://api:8080, asked who is signed in (GET /v1/me)
//   LOGIT_DEV_USER       local only: treat every caller as this person, skip the platform
//   LOGIT_BASE_PATH      URL prefix, default /log
//   LOGIT_AI             1 (default) or 0. Needs OPENROUTER_API_KEY unless LOGIT_AI_FAKE=1
//   LOGIT_QUESTIONS_PER_DAY  clarifying questions per person per day, default 5 (0 = never ask)
//   LOGIT_SEAL_AFTER_MS  an open entry seals after this long quiet, default 120000
//   OPENROUTER_API_KEY   the platform's key. LOGIT_MODEL default anthropic/claude-haiku-5.5
//   LOGIT_AI_PER_DAY     model calls per person per day, default 500
//   LOGIT_STT_MODEL      speech-to-text over OpenRouter's realtime API, default elevenlabs/scribe-v2-realtime.
//                        LOGIT_STT=0 leaves listening to the browser's own speech recognition.
//   PORT                 default 3000
import http from 'node:http';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { dirname, join, extname, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { pgLog, MAX_TEXT } from './store.js';
import { openRouterAI, fakeAI } from './ai.js';
import { attachTranscribe } from '../voice/transcribe-relay.js';
import * as wsLib from 'ws';

const here = dirname(fileURLToPath(import.meta.url));

export async function createApp(env = process.env, { fetch: f = fetch, log = console } = {}) {
  const BASE = (env.LOGIT_BASE_PATH ?? '/log').replace(/\/$/, '');
  const PLATFORM = (env.PLATFORM_URL || 'http://api:8080').replace(/\/$/, '');
  const store = await pgLog(env.DATABASE_URL, { log, ...(env.LOGIT_SEAL_AFTER_MS ? { sealAfterMs: Number(env.LOGIT_SEAL_AFTER_MS) } : {}) });
  const aiOn = env.LOGIT_AI !== '0' && (env.LOGIT_AI_FAKE === '1' || !!env.OPENROUTER_API_KEY);
  const ai = !aiOn ? null : env.LOGIT_AI_FAKE === '1' ? fakeAI()
    : openRouterAI({ key: env.OPENROUTER_API_KEY, model: env.LOGIT_MODEL || 'anthropic/claude-haiku-5.5', fetch: f, maxPerDay: Number(env.LOGIT_AI_PER_DAY || 500) });

  // ------------------------------------------------------------ who is calling
  const seen = new Map(); // cookie header -> { owner, until }
  const ownerKey = (id) => createHash('sha256').update('logit:' + id).digest('hex').slice(0, 32);
  async function whoami(req) {
    if (env.LOGIT_DEV_USER) return ownerKey(env.LOGIT_DEV_USER);
    const cookie = req.headers.cookie || '';
    if (!cookie.includes('platform_token=')) return null;
    const hit = seen.get(cookie);
    if (hit && hit.until > Date.now()) return hit.owner;
    const r = await f(`${PLATFORM}/v1/me`, { headers: { cookie } });
    if (!r.ok) return null;
    const me = await r.json();
    const owner = me?.id && me.id !== 'anon' ? ownerKey(me.id) : null;
    if (seen.size > 5000) seen.clear();
    seen.set(cookie, { owner, until: Date.now() + 60_000 });
    return owner;
  }

  // ------------------------------------------------------------ helpers
  const send = (res, status, body, headers = {}) => {
    const data = typeof body === 'string' || Buffer.isBuffer(body) ? body : JSON.stringify(body);
    res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', ...headers });
    res.end(data);
  };
  async function body(req) {
    let size = 0; const chunks = [];
    for await (const c of req) { size += c.length; if (size > 128 * 1024) throw Object.assign(new Error('too big'), { status: 413 }); chunks.push(c); }
    try { return JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}'); } catch { throw Object.assign(new Error('bad json'), { status: 400 }); }
  }
  const int = (v) => (v != null && /^\d{1,15}$/.test(String(v)) ? Number(v) : null);
  // Same-origin writes only. The platform cookie is SameSite=Strict already; this is a second lock.
  const sameOrigin = (req) => !req.headers.origin || new URL(req.headers.origin).host === req.headers.host;

  const textField = (v, name) => {
    if (v == null) return null;
    const t = String(v).trim();
    if (!t) throw Object.assign(new Error(`${name} is empty`), { status: 400, code: 'empty' });
    if (t.length > MAX_TEXT) throw Object.assign(new Error(`${name} is too long`), { status: 413, code: 'too_long' });
    return t;
  };
  const QUESTIONS_PER_DAY = Number(env.LOGIT_QUESTIONS_PER_DAY ?? 5);
  const STT = env.LOGIT_STT !== '0' && env.OPENROUTER_API_KEY ? (env.LOGIT_STT_MODEL || 'elevenlabs/scribe-v2-realtime') : null;

  // What the agent understood from what was heard. Nothing heard is kept: if the agent is off or
  // fails, the transcript itself becomes the entry's text (text_by "speech").
  async function understood(owner, heard, before, { ask }) {
    if (!ai) return { text: heard, by: 'speech' };
    try {
      const earlier = (await store.page(owner, { before, limit: 8 })).entries;
      const canAsk = ask && QUESTIONS_PER_DAY > 0 && (await store.questions.askedToday(owner)) < QUESTIONS_PER_DAY;
      const u = await ai.understand(owner, heard, earlier, { ask: canAsk });
      return { text: u.text.slice(0, MAX_TEXT), by: 'agent', question: u.question, choices: u.choices };
    } catch (err) {
      log.error('understand', err.message);
      return { text: heard, by: 'speech' };
    }
  }

  // ------------------------------------------------------------ routes
  // The log's tools: add, amend, seal, browse, get one, search, export, delete, and "since N"
  // for the memory layer. Clarifying questions: answer or skip.
  async function apiRoute(req, res, path, url) {
    const owner = await whoami(req);
    if (path === '/me') return send(res, 200, { signedIn: !!owner, ai: !!ai, listen: !!STT });
    if (!owner) return send(res, 401, { error: 'sign_in' });
    if (req.method !== 'GET' && !sameOrigin(req)) return send(res, 403, { error: 'origin' });
    const q = url.searchParams;
    let m;

    if (path === '/entries' && req.method === 'GET') {
      const around = int(q.get('around'));
      if (around) return send(res, 200, { entries: await store.around(owner, around) });
      const limit = Math.min(int(q.get('limit')) || 50, 200);
      return send(res, 200, await store.page(owner, { before: int(q.get('before')), limit }));
    }
    if (path === '/entries' && req.method === 'POST') {
      const b = await body(req);
      if (b.heard != null) {                        // spoken: the agent writes it down
        const heard = textField(b.heard, 'heard');
        const u = await understood(owner, heard, null, { ask: true });
        const e = await store.append(owner, { text: u.text, source: 'voice', by: u.by });
        if (u.question) { await store.questions.ask(owner, e.n, u.question, u.choices); e.question = { text: u.question, choices: u.choices }; }
        return send(res, 201, e);
      }
      const text = textField(b.text, 'text');
      if (!text) return send(res, 400, { error: 'empty' });
      return send(res, 201, await store.append(owner, { text, source: 'typed', by: 'person' }));
    }
    if ((m = path.match(/^\/entries\/(\d{1,15})$/))) {
      const n = Number(m[1]);
      if (req.method === 'GET') { const e = await store.get(owner, n); return e ? send(res, 200, e) : send(res, 404, { error: 'not_found' }); }
      if (req.method === 'DELETE') return (await store.remove(owner, n)) ? send(res, 200, { deleted: n }) : send(res, 404, { error: 'not_found' });
    }
    if ((m = path.match(/^\/entries\/(\d{1,15})\/amend$/)) && req.method === 'POST') {
      const n = Number(m[1]);
      const b = await body(req);
      const cur = await store.get(owner, n);
      if (!cur) return send(res, 404, { error: 'not_found' });
      if (b.heard != null) {                        // said again, or more added to it, by voice
        const heard = textField(b.heard, 'heard');
        const said = b.mode === 'add' ? `${cur.text} ${heard}` : heard;
        const u = await understood(owner, said, n, { ask: false });
        return send(res, 200, await store.amend(owner, n, { text: u.text, by: u.by, expect: cur.text }));
      }
      const text = textField(b.text, 'text');
      if (!text) return send(res, 400, { error: 'empty' });
      return send(res, 200, await store.amend(owner, n, { text, by: 'person' }));
    }
    if ((m = path.match(/^\/entries\/(\d{1,15})\/answer$/)) && req.method === 'POST') {
      const n = Number(m[1]);
      const b = await body(req);
      const question = await store.questions.open(owner, n);
      if (!question) return send(res, 404, { error: 'no_question' });
      if (b.skip === true) { await store.questions.close(owner, n, 'skipped'); return send(res, 200, await store.get(owner, n)); }
      const answer = textField(b.answer, 'answer');
      if (!answer) return send(res, 400, { error: 'empty' });
      const cur = await store.get(owner, n);
      let text;
      try { text = ai ? await ai.answer(owner, cur.text, question.text, answer) : null; }
      catch (err) { log.error('answer', err.message); return send(res, 502, { error: 'ai_unavailable' }); }
      if (!text) return send(res, 404, { error: 'ai_off' });
      await store.amend(owner, n, { text: text.slice(0, MAX_TEXT), by: 'agent', expect: cur.text });
      await store.questions.close(owner, n, 'answered');
      return send(res, 200, await store.get(owner, n));
    }
    if (path === '/seal' && req.method === 'POST') return send(res, 200, { sealed: await store.seal(owner) });
    if (path === '/search' && req.method === 'GET') return send(res, 200, await store.search(owner, q.get('q') || '', { before: int(q.get('before')) }));
    if (path === '/since' && req.method === 'GET') return send(res, 200, await store.since(owner, int(q.get('n')) || 0, Math.min(int(q.get('limit')) || 200, 1000)));
    if (path === '/export' && req.method === 'GET') {
      const fmt = q.get('format') === 'jsonl' ? 'jsonl' : 'txt';
      res.writeHead(200, {
        'content-type': fmt === 'txt' ? 'text/plain; charset=utf-8' : 'application/x-ndjson',
        'content-disposition': `attachment; filename="log-${new Date().toISOString().slice(0, 10)}.${fmt}"`,
        'cache-control': 'no-store',
      });
      for await (const e of store.all(owner)) {
        const { question, ...rest } = e;
        res.write(fmt === 'jsonl' ? JSON.stringify({ ...rest, at: new Date(e.at).toISOString() }) + '\n'
          : `${String(e.n).padStart(4, '0')}  ${new Date(e.at).toISOString()}\n${e.text}\n\n`);
      }
      return res.end();
    }
    return send(res, 404, { error: 'not_found' });
  }

  const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.webmanifest': 'application/manifest+json' };
  async function staticFile(res, rel) {
    const safe = normalize(rel || 'index.html').replace(/^(\.\.[/\\])+/, '');
    try {
      // voice.js and listen.js come from the shared voice module (apps/voice)
      const data = await readFile(join(here, 'public', safe)).catch((err) => {
        if (safe === 'voice.js' || safe === 'listen.js') return readFile(join(here, '..', 'voice', safe));
        throw err;
      });
      res.writeHead(200, { 'content-type': TYPES[extname(safe)] || 'application/octet-stream', 'cache-control': 'no-cache' });
      res.end(data);
    } catch { send(res, 404, { error: 'not_found' }); }
  }

  const server = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://x');
      let p = url.pathname;
      if (BASE && p === '/') return send(res, 302, '', { location: BASE + '/' });
      if (BASE && p !== BASE && !p.startsWith(BASE + '/')) return send(res, 404, { error: 'not_found' });
      p = p.slice(BASE.length) || '/';
      if (p === '/healthz') return send(res, 200, { ok: true, store: store.kind, ai: ai ? ai.model : false, listen: STT || 'browser' });
      if (p.startsWith('/api/')) return await apiRoute(req, res, p.slice(4), url);
      if (req.method !== 'GET') return send(res, 405, { error: 'method' });
      if (p === '' ) return send(res, 302, '', { location: BASE + '/' });
      return await staticFile(res, p.slice(1));
    } catch (err) {
      if (!res.headersSent) send(res, err.status || 500, { error: err.code || (err.status ? err.message : 'server_error'), message: err.status ? err.message : undefined });
      if (!err.status) log.error(err);
      // status errors from the store (sealed, not found) carry their own message
    }
  });
  server.on('close', () => store.close());

  // Listening: the browser streams the mic here and the words come back as they are heard
  // (apps/voice/transcribe-relay.js). One live connection per person at a time.
  if (STT) {
    const listening = new Set();
    attachTranscribe(server, {
      ws: wsLib, path: `${BASE}/api/listen`, key: env.OPENROUTER_API_KEY, model: STT, log,
      async open(req) {
        if (!sameOrigin(req)) throw Object.assign(new Error('origin'), { code: 'origin' });
        const owner = await whoami(req);
        if (!owner) throw Object.assign(new Error('sign in'), { code: 'sign_in' });
        if (listening.has(owner)) throw Object.assign(new Error('already listening on another device'), { code: 'busy' });
        listening.add(owner);
        req.socket.once('close', () => listening.delete(owner));
      },
    });
  }
  return { server, store, base: BASE };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const { server, base, store } = await createApp();
  const port = Number(process.env.PORT || 3000);
  server.listen(port, () => console.log(`log it on :${port}${base}/  store: ${store.kind}`));
}
