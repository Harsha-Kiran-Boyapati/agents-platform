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
//   OPENROUTER_API_KEY  turns on live voice: Gemini Live through OpenRouter's realtime API
//   COACH_LIVE_MODEL    default google/gemini-3.8-live;  COACH_LIVE_VOICE optional voice name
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
import { attachRealtime } from '../voice/realtime-relay.js';
import * as wsLib from 'ws';
import { readFileSync } from 'node:fs';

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

// ---------------------------------------------------------------- live voice (Gemini Live)
const LIVE_KEY = process.env.COACH_LIVE === '0' ? '' : (process.env.OPENROUTER_API_KEY || '');
const LIVE_MODEL = process.env.COACH_LIVE_MODEL || 'google/gemini-3.8-live';
const SYSTEM = readFileSync(join(here, 'system_prompt.md'), 'utf8');
const VOICE_NOTES = `
Live voice
- You are in a live voice call. The person can interrupt you at any time; if they do, stop and listen.
- When they commit to a concrete career step, say it back in one sentence and call save_todo.
- In their first session, learn their name and, one at a time and conversationally, these five things: their role, level, company and how long they've been there; what they're proudest of this year and what changed because of it; who above their manager knows their name; where they want to be in two years; one thing they keep putting off learning. When you have their name, call save_profile, and call it again as you learn the rest. Don't make it feel like a form.
- Never mention tools, notes or the app.`;
const FIRST_SESSION = `[App: this is their very first session. Introduce yourself in one short sentence as their career coach, then ask what you should call them. Speak only that.]`;
const END_PROMPT = `[App: the person just ended the session. Do not speak. Call save_session_note now with the note for this session.]`;
const LIVE_TOOLS = [
  { type: 'function', name: 'save_profile', description: 'Save what you learned about the person in their first session.',
    parameters: { type: 'object', properties: {
      name: { type: 'string', description: 'What they want to be called' },
      role: { type: 'string', description: 'Role, level, company and how long there' },
      proudest: { type: 'string' }, known_by: { type: 'string', description: 'Who above their manager knows their name' },
      two_years: { type: 'string', description: 'Where they want to be in two years' }, putting_off: { type: 'string', description: 'What they keep putting off learning' } },
      required: ['name'] } },
  { type: 'function', name: 'save_todo', description: 'Add a concrete career step the person just committed to.',
    parameters: { type: 'object', properties: { text: { type: 'string', description: 'The step, in a few words' }, due: { type: 'string', description: 'Short due label like "Due Fri", or empty' } }, required: ['text'] } },
  { type: 'function', name: 'save_session_note', description: 'Save the note for this session when it ends.',
    parameters: { type: 'object', properties: {
      talked: { type: 'string', description: 'One sentence: what we talked about' },
      decided: { type: 'string', description: 'One sentence: what they decided, or empty' },
      promised: { type: 'string', description: 'One sentence: what they promised to do, or empty' },
      summary: { type: 'string', description: 'One short sentence for their history list' },
      about: { type: 'string', description: '3 to 6 sentences: everything worth remembering about this person, updating what you knew before' } },
      required: ['talked', 'summary', 'about'] } },
];
const INTRO_Q = {
  role: "What's your role, level and company, and how long have you been there?",
  proudest: 'What are you proudest of this year, and what changed because of it?',
  known_by: 'Who above your manager knows your name?',
  two_years: 'Where do you want to be in two years?',
  putting_off: "What's one thing you keep putting off learning?",
};

async function openLive(url) {
  const uid = url.searchParams.get('uid');
  if (!validUid(uid)) throw Object.assign(new Error('bad uid'), { code: 'bad_uid' });
  if (!allowTurn(uid)) throw Object.assign(new Error('slow down'), { code: 'slow_down' });
  const p = await person(uid);
  const call = { startedAt: Date.now(), todos: [], note: null };
  const note = memoryNote(p);
  return {
    instructions: SYSTEM + '\n' + VOICE_NOTES,
    tools: LIVE_TOOLS,
    kickoff: note || FIRST_SESSION,
    endPrompt: END_PROMPT,
    endTool: 'save_session_note',
    async onTool(name, args) {
      const q = await person(uid);
      if (name === 'save_profile') {
        if (args.name) q.name = String(args.name).slice(0, 60);
        q.onboarded = true;
        const intro = Object.fromEntries((q.intro || []).map((x) => [x.q, x.a]));
        for (const [k, question] of Object.entries(INTRO_Q)) if (args[k]) intro[question] = String(args[k]).slice(0, 2000);
        q.intro = Object.entries(intro).map(([qq, a]) => ({ q: qq, a }));
        await memory.put(uid, q);
        return { ok: true };
      }
      if (name === 'save_todo') {
        if (args.text) call.todos.push({ id: randomUUID(), text: String(args.text).slice(0, 200), due: String(args.due || '').slice(0, 40), done: false });
        return { ok: true };
      }
      if (name === 'save_session_note') { call.note = args; return { ok: true }; }
      return { ok: false, error: 'unknown tool' };
    },
    async onEnd({ said }) {
      const q = await person(uid);
      const minutes = Math.max(1, Math.round((Date.now() - call.startedAt) / 60000));
      let n = call.note;
      if (!n && said.length > 1 && !MOCK && process.env.PLATFORM_API_TOKEN) {
        // the model didn't write its note in time: have the platform write it from what the coach said
        try {
          const prompt = NOTE_PROMPT(q.summary) + '\n\nWhat the coach said in this session, in order:\n' + said.map((x) => `- ${x}`).join('\n');
          const { greeting } = await coach.open(uid, q.name, prompt);
          n = parseNote(greeting, q.summary);
        } catch (err) { console.error('live note fallback', err.message); }
      }
      n = n || { talked: said.length > 1 ? 'A conversation with your coach.' : 'A short check-in.', summary: 'A short check-in.' };
      const s = {
        n: q.sessions.length + 1, at: call.startedAt, minutes,
        talked: String(n.talked || ''), decided: String(n.decided || ''), promised: String(n.promised || ''),
        summary: String(n.summary || n.talked || ''),
        todos: call.todos.concat((n.todos || []).map((t) => ({ id: randomUUID(), text: String(t.text || ''), due: String(t.due || ''), done: false })).filter((t) => t.text)).slice(0, 5),
      };
      if (n.about) q.summary = String(n.about);
      q.onboarded = true;
      q.sessions.push(s);
      await memory.put(uid, q);
      return s;
    },
  };
}

// ---------------------------------------------------------------- app
const app = express();
app.use(express.json({ limit: '64kb' }));
const api = express.Router();
const wrap = (fn) => (req, res) => fn(req, res).catch((err) => {
  console.error(req.path, err);
  if (!res.headersSent) res.status(502).json({ error: err.code || 'coach_unavailable' });
});

api.get('/config', (_req, res) => res.json({ tts: tts.enabled, live: !!LIVE_KEY }));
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
app.get(`${BASE}/healthz`, (_req, res) => res.json({ ok: true, mock: MOCK, memory: memory.kind, voice: LIVE_KEY ? LIVE_MODEL : tts.enabled ? tts.voice : 'browser' }));
for (const f of ['voice.js', 'live.js']) app.get(`${BASE}/${f}`, (_req, res) => res.type('text/javascript').sendFile(join(here, '..', 'voice', f)));
app.use(BASE || '/', express.static(join(here, 'public'), { index: 'index.html' }));
if (BASE) app.get('/', (_req, res) => res.redirect(BASE + '/'));

const server = app.listen(PORT, () => console.log(`career coach on :${PORT}${BASE}/ ${MOCK ? '(mock coach)' : '(agents-platform)'}, memory: ${memory.kind}, voice: ${LIVE_KEY ? LIVE_MODEL + ' via OpenRouter' : 'browser'}`));
if (LIVE_KEY) attachRealtime(server, { ws: wsLib, path: `${BASE}/api/live`, key: LIVE_KEY, model: LIVE_MODEL, voice: process.env.COACH_LIVE_VOICE || null, open: openLive });
// Register the agent at boot, so the first call doesn't wait for it. A failure here is
// logged and retried on the first call.
if (!MOCK && coach.ensureAgent) coach.ensureAgent().catch((err) => console.error('agent setup failed (retried on first call):', err.message));
