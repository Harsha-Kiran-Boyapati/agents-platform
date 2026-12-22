// Career Coach: the app from the approved mock, on harsha's own stack.
//
// Voice runs in the browser (speech recognition + speech synthesis). The coaching runs on
// agents-platform (this repo's API), which calls the model through OpenRouter with the key
// the platform already has. Each person's memory (name, onboarding answers, running summary,
// notes, to-dos) is kept by this app (memory.js) and handed to the coach at each call's start.
//
// Env:
//   PLATFORM_URL        default http://api:8080 (the platform inside docker compose)
//   PLATFORM_API_TOKEN  the platform's admin token (already in the server's .env)
//   COACH_MODEL         OpenRouter model id (default anthropic/claude-sonnet-5.5)
//   COACH_AGENT_ID      optional: use this platform agent instead of finding/creating one
//   COACH_BASE_PATH     URL prefix the app is served under (default /coach)
//   COACH_DATA_DIR      file memory location (default ./data)
//   MEMSTORE_URL, MEMSTORE_KEY, MEMSTORE_STORE_ID   optional: keep memory in the memory store
//   COACH_MAX_TURNS_PER_HOUR   per-person cap on messages (default 60)
//   DEEPGRAM_API_KEY    optional: speak with a real voice (Deepgram Aura) instead of the browser's
//   TTS_VOICE           Deepgram voice, default aura-2-orion-en
//   COACH_MOCK=1        fake coach for local testing, no platform calls
//   PORT                default 3000
import express from 'express';
import { randomUUID } from 'node:crypto';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fileMemory, memstoreMemory } from './memory.js';
import { platformCoach } from './platform-coach.js';
import { createTts } from '../voice/tts.js';

const here = dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PORT || 3000);
const BASE = (process.env.COACH_BASE_PATH ?? '/coach').replace(/\/$/, '');
const MOCK = process.env.COACH_MOCK === '1';
const MAX_TURNS = Number(process.env.COACH_MAX_TURNS_PER_HOUR || 60);
const DATA_DIR = process.env.COACH_DATA_DIR || join(here, 'data');

// ---------------------------------------------------------------- coach and memory
const coach = MOCK
  ? (await import('./mock-coach.js')).default
  : platformCoach({
      url: process.env.PLATFORM_URL || 'http://api:8080',
      token: process.env.PLATFORM_API_TOKEN || '',
      model: process.env.COACH_MODEL || 'anthropic/claude-sonnet-5.5',
      agentId: process.env.COACH_AGENT_ID || null,
    });
const memory = process.env.MEMSTORE_URL
  ? memstoreMemory({ url: process.env.MEMSTORE_URL, key: process.env.MEMSTORE_KEY, storeId: process.env.MEMSTORE_STORE_ID })
  : fileMemory(DATA_DIR);

const tts = createTts();

const blank = () => ({ name: '', onboarded: false, createdAt: Date.now(), intro: [], summary: '', todos: [], sessions: [] });
async function person(uid) { return (await memory.get(uid)) || blank(); }
const validUid = (u) => typeof u === 'string' && /^[a-zA-Z0-9-]{8,64}$/.test(u);

// live calls, in memory: uid -> { session, startedAt, transcript[] }
const live = new Map();
const turns = new Map();
function allowTurn(uid) {
  const now = Date.now();
  const list = (turns.get(uid) || []).filter((t) => now - t < 3600_000);
  if (list.length >= MAX_TURNS) return false;
  list.push(now); turns.set(uid, list);
  return true;
}

// What the coach "remembers" about a person, handed over at the start of each call.
function memoryNote(p) {
  const parts = [];
  if (p.name) parts.push(`Their name: ${p.name}.`);
  if (p.summary) parts.push(`What you know about them so far: ${p.summary}`);
  if (!p.sessions.length && p.intro?.length) {
    parts.push('This is their first session. In onboarding they answered these questions out loud:\n' +
      p.intro.map((x) => `Q: ${x.q}\nA: ${x.a || '(skipped)'}`).join('\n'));
  }
  const recent = p.sessions.slice(-3).reverse();
  if (recent.length) {
    parts.push('Your notes from recent sessions, newest first:\n' + recent.map((s) =>
      `- Session ${s.n} (${new Date(s.at).toDateString()}): ${[s.talked, s.decided && `Decided: ${s.decided}`, s.promised && `Promised: ${s.promised}`].filter(Boolean).join(' ')}`).join('\n'));
  }
  const open = p.todos.filter((t) => !t.done).slice(0, 5);
  if (open.length) parts.push('Their open career to-dos: ' + open.map((t) => `${t.text}${t.due ? ` (${t.due})` : ''}`).join('; ') + '.');
  if (!parts.length) return null;
  return `[App: notes for this session. Treat them as what you remember. Then greet them${p.name ? ' by name' : ''} and ask one warm opening question. Speak only the greeting.]\n\n${parts.join('\n\n')}`;
}

const NOTE_PROMPT = (summary) => `[App: the person just ended the session. Do not speak to them. Reply with ONLY a JSON object, no other text, in this shape:
{"talked":"one sentence: what we talked about","decided":"one sentence: what they decided, or empty","promised":"one sentence: what they promised to do, or empty","summary":"one short sentence for their history list","todos":[{"text":"a concrete career to-do they committed to","due":"short due label like Due Fri, or empty"}],"about":"3 to 6 sentences: everything worth remembering about this person for future sessions (role, goals, situation, patterns, how they like to be coached), updating what you knew before"}
Use at most 3 to-dos, only ones they actually committed to. What you knew before: ${summary || 'nothing yet'}]`;

function parseNote(raw, prevSummary) {
  const m = String(raw || '').match(/\{[\s\S]*\}/);
  if (m) {
    try {
      const j = JSON.parse(m[0]);
      return {
        talked: String(j.talked || ''), decided: String(j.decided || ''), promised: String(j.promised || ''),
        summary: String(j.summary || j.talked || ''),
        todos: Array.isArray(j.todos) ? j.todos.slice(0, 3).map((t) => ({ text: String(t.text || ''), due: String(t.due || '') })).filter((t) => t.text) : [],
        about: String(j.about || prevSummary || ''),
      };
    } catch { /* fall through */ }
  }
  const text = String(raw || '').trim();
  return { talked: text.slice(0, 400), decided: '', promised: '', summary: text.slice(0, 160), todos: [], about: prevSummary || '' };
}

// ---------------------------------------------------------------- app
const app = express();
app.use(express.json({ limit: '64kb' }));
const api = express.Router();
const wrap = (fn) => (req, res) => fn(req, res).catch((err) => {
  console.error(req.path, err);
  if (!res.headersSent) res.status(502).json({ error: err.code || 'coach_unavailable' });
});

api.get('/config', (_req, res) => res.json({ tts: tts.enabled }));
if (tts.enabled) api.post('/tts', tts.handler);

api.get('/state', wrap(async (req, res) => {
  const uid = req.query.uid;
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = await person(uid);
  res.json({ name: p.name, onboarded: p.onboarded, createdAt: p.createdAt, todos: p.todos, sessions: p.sessions.slice().reverse() });
}));

api.post('/onboard', wrap(async (req, res) => {
  const { uid, name, answers } = req.body || {};
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = await person(uid);
  p.name = String(name || '').slice(0, 60).trim();
  p.onboarded = true;
  p.intro = (Array.isArray(answers) ? answers : []).slice(0, 10).map((a) => ({ q: String(a.q || '').slice(0, 300), a: String(a.a || '').slice(0, 2000) }));
  await memory.put(uid, p);
  res.json({ ok: true });
}));

api.post('/call/start', wrap(async (req, res) => {
  const { uid } = req.body || {};
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = await person(uid);
  const prev = live.get(uid);
  if (prev) { live.delete(uid); try { await coach.close(prev.session); } catch {} }
  const { session, greeting } = await coach.open(uid, p.name, memoryNote(p));
  const opening = greeting || "Hey, I'm your career coach. What's on your mind about work today?";
  live.set(uid, { session, startedAt: Date.now(), transcript: [{ who: 'coach', text: opening }] });
  res.json({ greeting: opening, session: p.sessions.length + 1 });
}));

api.post('/call/say', async (req, res) => {
  const { uid, text } = req.body || {};
  const call = live.get(uid);
  if (!validUid(uid) || !call) return res.status(400).json({ error: 'no call' });
  const said = String(text || '').trim().slice(0, 4000);
  if (!said) return res.status(400).json({ error: 'empty' });
  if (!allowTurn(uid)) return res.status(429).json({ error: 'slow_down' });
  call.transcript.push({ who: 'me', text: said });
  res.setHeader('Content-Type', 'text/event-stream');
  res.setHeader('Cache-Control', 'no-cache');
  res.setHeader('X-Accel-Buffering', 'no');
  res.flushHeaders();
  let full = '';
  try {
    for await (const chunk of coach.stream(call.session, said)) {
      full += chunk.delta;
      res.write(`data: ${JSON.stringify(chunk.delta)}\n\n`);
    }
    call.transcript.push({ who: 'coach', text: full });
    res.write('event: done\ndata: {}\n\n');
  } catch (err) {
    console.error('call/say', err);
    res.write(`event: error\ndata: ${JSON.stringify(err.code || 'coach_unavailable')}\n\n`);
  }
  res.end();
});

api.post('/call/end', wrap(async (req, res) => {
  const { uid } = req.body || {};
  const call = live.get(uid);
  if (!validUid(uid) || !call) return res.status(400).json({ error: 'no call' });
  live.delete(uid);
  const p = await person(uid);
  const minutes = Math.max(1, Math.round((Date.now() - call.startedAt) / 60000));
  const spoke = call.transcript.some((t) => t.who === 'me');
  let note = { talked: '', decided: '', promised: '', summary: 'A short check-in.', todos: [], about: p.summary };
  if (spoke) {
    try { note = parseNote(await coach.run(call.session, NOTE_PROMPT(p.summary)), p.summary); }
    catch (err) { console.error('call/end note', err); }
  }
  try { await coach.close(call.session); } catch {}
  const { about, ...rest } = note;
  const s = { n: p.sessions.length + 1, at: call.startedAt, minutes, ...rest, todos: rest.todos.map((t) => ({ id: randomUUID(), ...t, done: false })) };
  p.sessions.push(s);
  p.summary = about || p.summary;
  await memory.put(uid, p);
  res.json(s);
}));

api.post('/todos/add', wrap(async (req, res) => {
  const { uid, session } = req.body || {};
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = await person(uid);
  const s = p.sessions.find((x) => x.n === Number(session));
  if (s && !s.added) {
    p.todos = s.todos.map((t) => ({ ...t })).concat(p.todos).slice(0, 20);
    s.added = true;
    await memory.put(uid, p);
  }
  res.json({ todos: p.todos });
}));

api.post('/todos/toggle', wrap(async (req, res) => {
  const { uid, id } = req.body || {};
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = await person(uid);
  const t = p.todos.find((x) => x.id === id);
  if (t) { t.done = !t.done; await memory.put(uid, p); }
  res.json({ todos: p.todos });
}));

app.use(`${BASE}/api`, api);
app.get(`${BASE}/healthz`, (_req, res) => res.json({ ok: true, mock: MOCK, memory: memory.kind, tts: tts.enabled ? tts.voice : 'browser' }));
app.get(`${BASE}/voice.js`, (_req, res) => res.type('text/javascript').sendFile(join(here, '..', 'voice', 'voice.js')));
app.use(BASE || '/', express.static(join(here, 'public'), { index: 'index.html' }));
if (BASE) app.get('/', (_req, res) => res.redirect(BASE + '/'));

app.listen(PORT, () => console.log(`career coach on :${PORT}${BASE}/ ${MOCK ? '(mock coach)' : '(agents-platform)'}, memory: ${memory.kind}`));
// Register the agent at boot, so the first call doesn't wait for it. A failure here is
// logged and retried on the first call.
if (!MOCK && coach.ensureAgent) coach.ensureAgent().catch((err) => console.error('agent setup failed (retried on first call):', err.message));
