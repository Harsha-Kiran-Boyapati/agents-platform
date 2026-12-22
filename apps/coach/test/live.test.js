// Live voice path, end to end against stand-ins: a fake browser <-> the coach's relay <-> a
// fake OpenRouter realtime API.   node test/live.test.js
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';
import WebSocket from 'ws';

const here = dirname(fileURLToPath(import.meta.url));
const procs = [];
const run = (file, env) => { const p = spawn(process.execPath, [file], { env: { ...process.env, ...env }, stdio: 'inherit' }); procs.push(p); };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
run(join(here, 'fake-realtime.mjs'), { FAKE_RT_PORT: '8098' });
await wait(400);
run(join(here, '..', 'server.js'), { COACH_MOCK: '1', OPENROUTER_API_KEY: 'sk-test', OPENROUTER_REALTIME_URL: 'ws://127.0.0.1:8098', COACH_DATA_DIR: mkdtempSync(join(tmpdir(), 'coach-')), PORT: '3997' });
await wait(1200);
const uid = 'live-user-0001';
try {
  const cfg = await (await fetch('http://127.0.0.1:3997/coach/api/config')).json();
  assert.equal(cfg.live, true);
  const ws = new WebSocket(`ws://127.0.0.1:3997/coach/api/live?uid=${uid}`);
  const got = []; ws.on('message', (m) => got.push(JSON.parse(m)));
  await new Promise((r) => ws.on('open', r));
  await wait(300);
  assert.ok(got.find((m) => m.t === 'ready'), 'ready');
  assert.ok(got.find((m) => m.t === 'said' && /What should I call you/.test(m.text)), 'first-session greeting');
  assert.ok(got.find((m) => m.t === 'audio'), 'audio down');
  ws.send(JSON.stringify({ t: 'text', text: 'My name is Riya' }));
  await wait(300);
  assert.ok(got.find((m) => m.t === 'tool' && m.name === 'save_profile'), 'profile saved');
  // 200 ms of silence-ish audio up, which the fake treats as speech -> a to-do
  for (let i = 0; i < 5; i++) ws.send(JSON.stringify({ t: 'audio', d: Buffer.alloc(1920).toString('base64') }));
  await wait(400);
  assert.ok(got.find((m) => m.t === 'interrupt'), 'barge-in');
  assert.ok(got.find((m) => m.t === 'tool' && m.name === 'save_todo'), 'to-do saved');
  ws.send(JSON.stringify({ t: 'end' }));
  await wait(600);
  const result = got.find((m) => m.t === 'result')?.data;
  assert.equal(result.talked, 'You want more scope.');
  assert.equal(result.todos[0].text, 'Ask to own the migration');
  const st = await (await fetch(`http://127.0.0.1:3997/coach/api/state?uid=${uid}`)).json();
  assert.equal(st.name, 'Riya'); assert.equal(st.onboarded, true); assert.equal(st.sessions.length, 1);
  console.log('ok: live greeting, typed turn, profile, barge-in, to-do, end note, memory');
} finally { procs.forEach((p) => p.kill()); }
