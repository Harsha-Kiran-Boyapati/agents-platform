// The listening relay end to end, against a stand-in for OpenRouter's realtime API speaking
// Scribe's protocol. Needs Postgres like log.test.js (the app opens its store on start).
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import pg from 'pg';
import { WebSocketServer, WebSocket } from 'ws';

const ADMIN_URL = process.env.TEST_DATABASE_URL || 'postgres://logit:logit@localhost:5432/postgres';
const DB = `logit_listen_${process.pid}`;
const url = ADMIN_URL.replace(/\/[^/]*$/, '/' + DB);
const quiet = { error() {}, log() {} };
let admin, upstream, upstreamUrl, seen = [];

before(async () => {
  admin = new pg.Client({ connectionString: ADMIN_URL }); await admin.connect(); await admin.query(`CREATE DATABASE ${DB}`);
  upstream = new WebSocketServer({ port: 0 });
  await new Promise((r) => upstream.on('listening', r));
  upstreamUrl = `ws://127.0.0.1:${upstream.address().port}/realtime`;
  upstream.on('connection', (sock, req) => {
    seen.push({ url: req.url, auth: req.headers.authorization, frames: [] });
    const me = seen[seen.length - 1];
    sock.send(JSON.stringify({ message_type: 'session_started', config: {} }));
    sock.on('message', (raw) => {
      const m = JSON.parse(raw.toString()); me.frames.push(m);
      if (m.message_type !== 'input_audio_chunk') return;
      if (me.frames.length === 1) sock.send(JSON.stringify({ message_type: 'partial_transcript', text: 'call the' }));
      if (me.frames.length === 2) sock.send(JSON.stringify({ message_type: 'committed_transcript', text: 'call the plumber' }));
      if (m.commit) sock.send(JSON.stringify({ message_type: 'committed_transcript', text: 'on thursday' }));
    });
  });
  process.env.OPENROUTER_REALTIME_URL = upstreamUrl;
});
after(async () => { upstream.close(); await admin.query(`DROP DATABASE IF EXISTS ${DB} WITH (FORCE)`); await admin.end(); });

async function serve(env = {}) {
  const { createApp } = await import('../server.js');
  const fetchFake = async (u, o) => String(u).endsWith('/v1/me')
    ? new Response(JSON.stringify({ id: (o.headers.cookie || '').includes('alice') ? 'key_alice' : 'anon' }))
    : new Response('no', { status: 500 });
  const { server } = await createApp({ DATABASE_URL: url, OPENROUTER_API_KEY: 'sk-test', LOGIT_AI: '0', ...env }, { fetch: fetchFake, log: quiet });
  await new Promise((r) => server.listen(0, r));
  return { server, base: `127.0.0.1:${server.address().port}` };
}
function connect(base, headers) {
  return new Promise((resolve) => {
    const ws = new WebSocket(`ws://${base}/log/api/listen?lang=en-IN`, { headers });
    const got = [];
    ws.on('message', (raw) => got.push(JSON.parse(raw.toString())));
    ws.on('open', () => resolve({ ws, got }));
    ws.on('error', () => resolve({ ws, got }));
  });
}
const until = async (fn, ms = 2000) => { const end = Date.now() + ms; while (Date.now() < end) { if (fn()) return true; await new Promise((r) => setTimeout(r, 20)); } return false; };

test('words come back as they are heard; a commit settles the rest', async () => {
  const { server, base } = await serve();
  try {
    const me = await (await fetch(`http://${base}/log/api/me`, { headers: { cookie: 'platform_token=alice' } })).json();
    assert.equal(me.listen, true);
    const { ws, got } = await connect(base, { cookie: 'platform_token=alice', origin: `http://${base}` });
    assert.ok(await until(() => got.some((m) => m.t === 'ready')));
    const pcm = Buffer.alloc(4800).toString('base64');
    ws.send(JSON.stringify({ t: 'audio', d: pcm }));
    ws.send(JSON.stringify({ t: 'audio', d: pcm }));
    assert.ok(await until(() => got.some((m) => m.t === 'final')));
    ws.send(JSON.stringify({ t: 'commit' }));
    assert.ok(await until(() => got.filter((m) => m.t === 'final').length === 2));
    assert.deepEqual(got.filter((m) => m.t !== 'ready').map((m) => [m.t, m.text]),
      [['partial', 'call the'], ['final', 'call the plumber'], ['final', 'on thursday']]);
    const up = seen.at(-1);
    assert.equal(up.auth, 'Bearer sk-test');
    const q = new URL(up.url, 'http://x').searchParams;
    assert.equal(q.get('model'), 'elevenlabs/scribe-v2-realtime');
    assert.equal(q.get('audio_format'), 'pcm_24000'); assert.equal(q.get('commit_strategy'), 'vad'); assert.equal(q.get('language_code'), 'en');
    assert.deepEqual(up.frames.map((f) => [f.message_type, f.commit, f.sample_rate]),
      [['input_audio_chunk', false, 24000], ['input_audio_chunk', false, 24000], ['input_audio_chunk', true, 24000]]);
    ws.send(JSON.stringify({ t: 'end' }));
    assert.ok(await until(() => ws.readyState === WebSocket.CLOSED));
  } finally { await new Promise((r) => server.close(r)); }
});

test('no sign-in, another site, or a second device at once is refused', async () => {
  const { server, base } = await serve();
  try {
    const a = await connect(base, { origin: `http://${base}` });
    assert.ok(await until(() => a.got.some((m) => m.t === 'error' && m.code === 'sign_in')));
    const b = await connect(base, { cookie: 'platform_token=alice', origin: 'https://evil.example' });
    assert.ok(await until(() => b.got.some((m) => m.t === 'error' && m.code === 'origin')));
    const c = await connect(base, { cookie: 'platform_token=alice', origin: `http://${base}` });
    assert.ok(await until(() => c.got.some((m) => m.t === 'ready')));
    const d = await connect(base, { cookie: 'platform_token=alice', origin: `http://${base}` });
    assert.ok(await until(() => d.got.some((m) => m.t === 'error' && m.code === 'busy')));
    c.ws.close();
  } finally { server.closeAllConnections?.(); await new Promise((r) => server.close(r)); }
});

test('without a key, or with LOGIT_STT=0, listening is left to the browser', async () => {
  const { server, base } = await serve({ LOGIT_STT: '0' });
  try {
    assert.equal((await (await fetch(`http://${base}/log/api/me`, { headers: { cookie: 'platform_token=alice' } })).json()).listen, false);
    assert.equal((await (await fetch(`http://${base}/log/healthz`)).json()).listen, 'browser');
  } finally { await new Promise((r) => server.close(r)); }
});
