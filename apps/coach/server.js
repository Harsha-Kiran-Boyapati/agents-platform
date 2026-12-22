// Career Coach: the app from the approved mock, talking to the Aramb "Career Coach" agent.
//
// Voice runs in the browser (speech recognition + speech synthesis). Aramb's public SDK
// is text only, so this server is a thin relay: one Aramb session per person, the reply
// streamed back as server-sent events, plus a small JSON store for to-dos and notes.
//
// Env:
//   ARAMB_API_KEY      required (unless COACH_MOCK=1). Server-side only, never sent to a browser.
//   COACH_AGENT_ID     the published Aramb agent (default: the Career Coach agent)
//   ARAMB_BASE_URL     optional, defaults to the SDK's hosted gateway
//   COACH_BASE_PATH    URL prefix the app is served under (default /coach)
//   COACH_DATA_DIR     where coach.json lives (default ./data)
//   COACH_MAX_TURNS_PER_HOUR   per-person cap on messages (default 60)
//   COACH_MOCK=1       fake coach for local testing, no Aramb calls
//   PORT               default 3000
import express from 'express';
import { randomUUID } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync, renameSync, existsSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PORT || 3000);
const BASE = (process.env.COACH_BASE_PATH ?? '/coach').replace(/\/$/, '');
const AGENT_ID = process.env.COACH_AGENT_ID || 'f01e1094-bc8e-4d45-8b56-5cc3f4a59e54';
const MOCK = process.env.COACH_MOCK === '1';
const MAX_TURNS = Number(process.env.COACH_MAX_TURNS_PER_HOUR || 60);
const DATA_DIR = process.env.COACH_DATA_DIR || join(here, 'data');

// ---------------------------------------------------------------- coach backend
let coach;
if (MOCK) {
  coach = (await import('./mock-coach.js')).default;
} else {
  if (!process.env.ARAMB_API_KEY) {
    console.error('ARAMB_API_KEY is not set (or set COACH_MOCK=1 to try the app without Aramb)');
    process.exit(1);
  }
  const { Aramb } = await import('@aramb-ai/sdk');
  const aramb = new Aramb({
    apiKey: process.env.ARAMB_API_KEY,
    ...(process.env.ARAMB_BASE_URL ? { baseUrl: process.env.ARAMB_BASE_URL } : {}),
  });
  coach = {
    async open(uid, name) {
      const subTenant = `coach_${uid}`;
      const { id, greeting } = await aramb.createConversation({ agentId: AGENT_ID, subTenant });
      const session = aramb.session({
        agentId: AGENT_ID, subTenant, conversationId: id,
        ...(name ? { subTenantDisplay: name } : {}),
      });
      session.on('error', (err) => console.error(`session ${uid}:`, err.code, err.message));
      return { session, greeting };
    },
    stream: (session, text) => session.stream(text),
    run: async (session, text) => (await session.run(text)).reply,
    close: (session) => session.close(),
  };
}

// ---------------------------------------------------------------- tiny JSON store
mkdirSync(DATA_DIR, { recursive: true });
const DB_FILE = join(DATA_DIR, 'coach.json');
let db = existsSync(DB_FILE) ? JSON.parse(readFileSync(DB_FILE, 'utf8')) : { people: {} };
function save() {
  const tmp = DB_FILE + '.tmp';
  writeFileSync(tmp, JSON.stringify(db, null, 2));
  renameSync(tmp, DB_FILE);
}
function person(uid) {
  if (!db.people[uid]) db.people[uid] = { name: '', onboarded: false, createdAt: Date.now(), todos: [], sessions: [] };
  return db.people[uid];
}
const validUid = (u) => typeof u === 'string' && /^[a-zA-Z0-9-]{8,64}$/.test(u);

// live calls, in memory: uid -> { session, startedAt, transcript[] }
const live = new Map();
// rate limit: uid -> [timestamps]
const turns = new Map();
function allowTurn(uid) {
  const now = Date.now();
  const list = (turns.get(uid) || []).filter((t) => now - t < 3600_000);
  if (list.length >= MAX_TURNS) return false;
  list.push(now);
  turns.set(uid, list);
  return true;
}

// ---------------------------------------------------------------- note extraction
const NOTE_PROMPT = `[App: the person just ended the session. Do not speak to them. Reply with ONLY a JSON object, no other text, in this shape:
{"talked":"one sentence: what we talked about","decided":"one sentence: what they decided, or empty","promised":"one sentence: what they promised to do, or empty","summary":"one short sentence for their history list","todos":[{"text":"a concrete career to-do they committed to","due":"short due label like Due Fri, or empty"}]}
Use at most 3 to-dos, only ones they actually committed to. Remember this note and these to-dos for next time.]`;

function parseNote(raw) {
  const m = String(raw || '').match(/\{[\s\S]*\}/);
  if (m) {
    try {
      const j = JSON.parse(m[0]);
      return {
        talked: String(j.talked || ''), decided: String(j.decided || ''), promised: String(j.promised || ''),
        summary: String(j.summary || j.talked || ''),
        todos: Array.isArray(j.todos) ? j.todos.slice(0, 3).map((t) => ({ text: String(t.text || ''), due: String(t.due || '') })).filter((t) => t.text) : [],
      };
    } catch { /* fall through */ }
  }
  const text = String(raw || '').trim();
  return { talked: text.slice(0, 400), decided: '', promised: '', summary: text.slice(0, 160), todos: [] };
}

// ---------------------------------------------------------------- app
const app = express();
app.use(express.json({ limit: '64kb' }));
const api = express.Router();

api.get('/state', (req, res) => {
  const uid = req.query.uid;
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = person(uid);
  res.json({ name: p.name, onboarded: p.onboarded, createdAt: p.createdAt, todos: p.todos, sessions: p.sessions.slice().reverse() });
});

api.post('/onboard', async (req, res) => {
  const { uid, name, answers } = req.body || {};
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = person(uid);
  p.name = String(name || '').slice(0, 60).trim();
  p.onboarded = true;
  p.intro = (Array.isArray(answers) ? answers : []).map((a) => ({ q: String(a.q || '').slice(0, 300), a: String(a.a || '').slice(0, 2000) }));
  save();
  res.json({ ok: true });
});

api.post('/call/start', async (req, res) => {
  const { uid } = req.body || {};
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = person(uid);
  try {
    const prev = live.get(uid);
    if (prev) { try { await coach.close(prev.session); } catch {} live.delete(uid); }
    const { session, greeting } = await coach.open(uid, p.name);
    const call = { session, startedAt: Date.now(), transcript: [], introPending: !!(p.intro && !p.introSent) };
    live.set(uid, call);
    let opening = greeting || "Hey, I'm your career coach. What's on your mind about work today?";
    // First call after onboarding: hand the coach what they said, so it remembers it.
    if (call.introPending) {
      const intro = p.intro.map((x) => `Q: ${x.q}\nA: ${x.a || '(skipped)'}`).join('\n\n');
      const msg = `[App: this is ${p.name || 'the person'}'s first session. In onboarding they answered these questions out loud. Remember them as part of your running summary of this person. Then greet them by name and ask one warm opening question. Speak only the greeting.]\n\n${intro}`;
      opening = await coach.run(session, msg);
      p.introSent = true; save();
    }
    call.transcript.push({ who: 'coach', text: opening });
    res.json({ greeting: opening, session: p.sessions.length + 1 });
  } catch (err) {
    console.error('call/start', err);
    res.status(502).json({ error: err.code || 'coach_unavailable' });
  }
});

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

api.post('/call/end', async (req, res) => {
  const { uid } = req.body || {};
  const call = live.get(uid);
  if (!validUid(uid) || !call) return res.status(400).json({ error: 'no call' });
  live.delete(uid);
  const p = person(uid);
  const minutes = Math.max(1, Math.round((Date.now() - call.startedAt) / 60000));
  const spoke = call.transcript.some((t) => t.who === 'me');
  let note = { talked: '', decided: '', promised: '', summary: 'A short check-in.', todos: [] };
  if (spoke) {
    try { note = parseNote(await coach.run(call.session, NOTE_PROMPT)); } catch (err) { console.error('call/end', err); }
  }
  try { await coach.close(call.session); } catch {}
  const s = { n: p.sessions.length + 1, at: call.startedAt, minutes, ...note, todos: note.todos.map((t) => ({ id: randomUUID(), ...t, done: false })) };
  p.sessions.push(s);
  save();
  res.json(s);
});

api.post('/todos/add', (req, res) => {
  const { uid, session } = req.body || {};
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = person(uid);
  const s = p.sessions.find((x) => x.n === Number(session));
  if (s && !s.added) {
    p.todos = s.todos.map((t) => ({ ...t })).concat(p.todos).slice(0, 20);
    s.added = true;
    save();
  }
  res.json({ todos: p.todos });
});

api.post('/todos/toggle', (req, res) => {
  const { uid, id } = req.body || {};
  if (!validUid(uid)) return res.status(400).json({ error: 'bad uid' });
  const p = person(uid);
  const t = p.todos.find((x) => x.id === id);
  if (t) { t.done = !t.done; save(); }
  res.json({ todos: p.todos });
});

app.use(`${BASE}/api`, api);
app.get(`${BASE}/healthz`, (_req, res) => res.json({ ok: true, mock: MOCK }));
app.use(BASE || '/', express.static(join(here, 'public'), { index: 'index.html' }));
if (BASE) app.get('/', (_req, res) => res.redirect(BASE + '/'));

app.listen(PORT, () => console.log(`career coach on :${PORT}${BASE}/ ${MOCK ? '(mock coach)' : `(aramb agent ${AGENT_ID})`}`));
