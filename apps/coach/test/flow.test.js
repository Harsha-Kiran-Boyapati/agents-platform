// End-to-end check of the coach against a stand-in for agents-platform's API:
//   node test/flow.test.js
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const here = dirname(fileURLToPath(import.meta.url));
const procs = [];
const run = (file, env) => { const p = spawn(process.execPath, [file], { env: { ...process.env, ...env }, stdio: 'inherit' }); procs.push(p); };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
run(join(here, 'fake-platform.mjs'), { FAKE_PORT: '8099' });
await wait(400);
run(join(here, '..', 'server.js'), { PLATFORM_URL: 'http://127.0.0.1:8099', PLATFORM_API_TOKEN: 'tok', COACH_DATA_DIR: mkdtempSync(join(tmpdir(), 'coach-')), PORT: '3998' });
await wait(1200);
const B = 'http://127.0.0.1:3998/coach/api/', uid = 'test-user-0001';
const post = async (p, b) => (await fetch(B + p, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ uid, ...b }) }));
try {
  assert.equal((await post('onboard', { name: 'Riya', answers: [{ q: 'role?', a: 'backend' }] })).status, 200);
  const start = await (await post('call/start', {})).json();
  assert.match(start.greeting, /Riya/);
  const said = await (await post('call/say', { text: 'I feel stuck' })).text();
  assert.match(said, /I feel stuck/); assert.match(said, /event: done/);
  const note = await (await post('call/end', {})).json();
  assert.equal(note.todos.length, 1);
  const todos = (await (await post('todos/add', { session: note.n })).json()).todos;
  assert.equal(todos[0].text, 'Ask to own the migration');
  const st = await (await fetch(B + 'state?uid=' + uid)).json();
  assert.equal(st.sessions.length, 1);
  console.log('ok: onboard, greeting with memory, spoken turn, note, to-dos');
} finally { procs.forEach((p) => p.kill()); }
