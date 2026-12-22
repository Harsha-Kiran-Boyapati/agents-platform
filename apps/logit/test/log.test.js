// Runs against a real Postgres. TEST_DATABASE_URL must point at a database the test may create a
// fresh database next to (the user needs CREATEDB).
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import pg from 'pg';
import { pgLog } from '../store.js';
import { createApp } from '../server.js';

const ADMIN_URL = process.env.TEST_DATABASE_URL || 'postgres://logit:logit@localhost:5432/postgres';
const DB = `logit_test_${process.pid}`;
const url = ADMIN_URL.replace(/\/[^/]*$/, '/' + DB);
const quiet = { error() {}, log() {} };
let admin;
before(async () => { admin = new pg.Client({ connectionString: ADMIN_URL }); await admin.connect(); await admin.query(`CREATE DATABASE ${DB}`); });
after(async () => { await admin.query(`DROP DATABASE IF EXISTS ${DB} WITH (FORCE)`); await admin.end(); });

let clock = Date.parse('2026-12-22T10:00:00Z');
const now = () => clock;
const add = (log, owner, text, by = 'agent') => log.append(owner, { text, source: 'voice', by });

test('one stream numbered 1, 2, 3; a new entry seals the one before', async () => {
  const log = await pgLog(url, { log: quiet, now });
  const a = await add(log, 'o1', 'First thing.');
  const b = await log.append('o1', { text: 'Second thing.', source: 'typed', by: 'person' });
  assert.equal(a.n, 1); assert.equal(b.n, 2); assert.equal(a.sealed, false);
  const p = await log.page('o1');
  assert.deepEqual(p.entries.map((e) => [e.n, e.sealed, e.text_by]), [[1, true, 'agent'], [2, false, 'person']]);
  assert.equal(p.count, 2); assert.equal('session' in p.entries[0], false); assert.equal('raw' in p.entries[0], false);
  assert.equal((await add(log, 'o2', 'Hello.')).n, 1); // another person has their own numbers
  await log.close();
});

test('a quiet open entry seals by itself after 2 minutes', async () => {
  const log = await pgLog(url, { log: quiet, now });
  await add(log, 'o3', 'Open for now.');
  clock += 60_000;
  await log.amend('o3', 1, { text: 'Still open, edited.', by: 'person' }); // an edit keeps it open longer
  clock += 90_000;
  assert.equal((await log.get('o3', 1)).sealed, false);
  clock += 31_000;
  const e = await log.get('o3', 1);
  assert.equal(e.sealed, true); assert.equal(e.rev, 1); assert.equal(e.text, 'Still open, edited.');
  await log.close();
});

test('open entries change in place; sealed ones only by a new version', async () => {
  const log = await pgLog(url, { log: quiet, now });
  await add(log, 'o4', 'Meet Ravi on Tuesday.');
  assert.equal((await log.amend('o4', 1, { text: 'Meet Ravi on Wednesday.', by: 'agent' })).rev, 1);
  await log.seal('o4');
  clock += 5000;
  const v2 = await log.amend('o4', 1, { text: 'Meet Ravi on Thursday.', by: 'person' });
  assert.equal(v2.rev, 2); assert.equal(v2.text_by, 'person');
  clock += 5000;
  assert.equal((await log.amend('o4', 1, { text: 'Meet Ravi on Friday.', by: 'person' })).rev, 3);
  const got = await log.get('o4', 1);
  assert.deepEqual(got.versions.map((v) => [v.rev, v.text]), [[1, 'Meet Ravi on Wednesday.'], [2, 'Meet Ravi on Thursday.']]);
  assert.ok(got.versions[1].at > got.versions[0].at);
  // a stale writer changes nothing
  await assert.rejects(log.amend('o4', 1, { text: 'x', by: 'agent', expect: 'Meet Ravi on Thursday.' }), (e) => e.code === 'changed');
  await log.close();
});

test('the database itself refuses to rewrite a sealed entry or a version', async () => {
  const log = await pgLog(url, { log: quiet, now });
  await add(log, 'o5', 'One.'); await add(log, 'o5', 'Two.');
  await log.amend('o5', 1, { text: 'One, fixed.', by: 'person' });
  await assert.rejects(log.pool.query("UPDATE logit.entries SET text = 'x' WHERE owner = 'o5' AND n = 1"), /new version/);
  await assert.rejects(log.pool.query("UPDATE logit.entries SET sealed_at = NULL WHERE owner = 'o5' AND n = 1"), /sealed/);
  await assert.rejects(log.pool.query("UPDATE logit.revisions SET text = 'x' WHERE owner = 'o5'"), /written once/);
  await log.close();
});

test('search, since, delete, export order, many devices at once', async () => {
  const log = await pgLog(url, { log: quiet, now });
  await add(log, 'o6', 'Bought milk and bread.');
  await add(log, 'o6', 'Call the plumber about 50% of the bill.');
  await add(log, 'o6', 'అమ్మకి ఫోన్ చేయాలి, milk.');
  assert.deepEqual((await log.search('o6', 'MILK')).entries.map((e) => e.n), [3, 1]);
  assert.deepEqual((await log.search('o6', 'milk bread')).entries.map((e) => e.n), [1]);
  assert.deepEqual((await log.search('o6', 'ఫోన్')).entries.map((e) => e.n), [3]);
  assert.deepEqual((await log.search('o6', '%')).entries.map((e) => e.n), [2]); // % is a character, not a wildcard
  const s = await log.since('o6', 0);
  assert.deepEqual(s.entries.map((e) => e.n), [1, 2]); assert.equal(s.next, 2); // #3 is open: not yet
  assert.equal(await log.remove('o6', 2), true);
  assert.equal((await add(log, 'o6', 'After delete.')).n, 4); // numbers are never reused
  const all = []; for await (const e of log.all('o6')) all.push(e.n);
  assert.deepEqual(all, [1, 3, 4]);
  const got = await Promise.all(Array.from({ length: 40 }, (_, i) => add(log, 'o7', `entry ${i}`)));
  assert.deepEqual(got.map((e) => e.n).sort((a, b) => a - b), Array.from({ length: 40 }, (_, i) => i + 1));
  assert.equal((await log.page('o7', { limit: 100 })).entries.filter((e) => !e.sealed).length, 1);
  await log.close();
});

// ---------------------------------------------------------------- HTTP
function fakePlatform() {
  return async (u, opts) => {
    if (String(u).endsWith('/v1/me')) {
      const c = opts.headers.cookie || '';
      const id = c.includes('platform_token=alice') ? 'key_alice' : c.includes('platform_token=bob') ? 'key_bob' : 'anon';
      return new Response(JSON.stringify({ admin: false, id }), { status: 200 });
    }
    throw new Error('unexpected fetch ' + u);
  };
}
async function serve(env) {
  const { server } = await createApp({ DATABASE_URL: url, LOGIT_AI_FAKE: '1', ...env }, { fetch: fakePlatform(), log: quiet });
  await new Promise((r) => server.listen(0, r));
  const base = `http://127.0.0.1:${server.address().port}/log`;
  const call = async (path, { method = 'GET', body, who = 'alice', origin } = {}) => {
    const r = await fetch(base + path, { method, headers: { 'content-type': 'application/json', ...(who ? { cookie: `platform_token=${who}` } : {}), ...(origin ? { origin } : {}) }, body: body ? JSON.stringify(body) : undefined });
    const text = await r.text();
    let json = null; try { json = JSON.parse(text); } catch {}
    return { status: r.status, json, text, headers: r.headers };
  };
  return { server, call };
}

test('HTTP: sign-in, spoken entries keep only what was understood, questions, fixes, export', async () => {
  const { server, call } = await serve({});
  try {
    assert.equal((await call('/healthz', { who: null })).json.ok, true);
    assert.deepEqual((await call('/api/me', { who: null })).json, { signedIn: false, ai: true, listen: false });
    assert.equal((await call('/api/entries', { who: null })).status, 401);
    assert.equal((await call('/api/entries', { who: 'nobody' })).status, 401);

    const a = await call('/api/entries', { method: 'POST', body: { heard: 'um so i need to uh call the bank' } });
    assert.equal(a.status, 201); assert.equal(a.json.n, 1);
    assert.equal(a.json.text, 'So i need to call the bank.'); assert.equal(a.json.text_by, 'agent');
    assert.doesNotMatch(JSON.stringify(a.json), /\bum\b/);
    // "add more" by voice to the open entry
    const more = await call('/api/entries/1/amend', { method: 'POST', body: { heard: 'about the card', mode: 'add' } });
    assert.equal(more.json.text, 'So i need to call the bank. about the card.');
    // typed fix while open: in place
    assert.equal((await call('/api/entries/1/amend', { method: 'POST', body: { text: 'Call the bank about the card.' } })).json.rev, 1);

    // a question, then an answer folded in as a new version once sealed
    const b = await call('/api/entries', { method: 'POST', body: { heard: 'tell him the lease goes next week' } });
    assert.deepEqual(b.json.question, { text: 'Who is "him"?', choices: ['Ravi', 'Arjun'] });
    assert.equal((await call('/api/entries/1')).json.sealed, true);
    await call('/api/entries', { method: 'POST', body: { text: 'Typed note.' } });
    const ans = await call('/api/entries/2/answer', { method: 'POST', body: { answer: 'Ravi' } });
    assert.equal(ans.json.text, 'Tell Ravi the lease goes next week.'); assert.equal(ans.json.rev, 2);
    assert.equal(ans.json.question, undefined);
    assert.equal((await call('/api/entries/2/answer', { method: 'POST', body: { answer: 'Ravi' } })).status, 404);
    const c = await call('/api/entries', { method: 'POST', body: { heard: 'ask him too' } });
    assert.equal((await call(`/api/entries/${c.json.n}/answer`, { method: 'POST', body: { skip: true } })).json.text, 'Ask him too.');

    // sealed + typed fix = new version
    const fix = await call('/api/entries/1/amend', { method: 'POST', body: { text: 'Call the bank about the debit card.' } });
    assert.equal(fix.json.rev, 2);
    assert.equal((await call('/api/entries/1')).json.versions.length, 1);

    // Bob sees none of Alice's log
    assert.deepEqual((await call('/api/entries', { who: 'bob' })).json.entries, []);
    assert.equal((await call('/api/entries/1', { who: 'bob' })).status, 404);

    assert.deepEqual((await call('/api/search?q=bank')).json.entries.map((e) => e.n), [1]);
    assert.equal((await call('/api/entries', { method: 'POST', body: { text: 'x' }, origin: 'https://evil.example' })).status, 403);
    assert.equal((await call('/api/entries', { method: 'POST', body: { text: '   ' } })).status, 400);

    const ex = await call('/api/export?format=txt');
    assert.match(ex.headers.get('content-disposition'), /attachment/);
    assert.match(ex.text, /^0001  .*\nCall the bank about the debit card\.\n/);
    const jl = (await call('/api/export?format=jsonl')).text.trim().split('\n').map((l) => JSON.parse(l));
    assert.deepEqual(jl.map((e) => e.n), [1, 2, 3, 4]);

    assert.deepEqual((await call('/api/seal', { method: 'POST' })).json.sealed, [4]);
    assert.deepEqual((await call('/api/since?n=0')).json.entries.map((e) => e.n), [1, 2, 3, 4]);

    const page = await call('/');
    assert.equal(page.status, 200); assert.match(page.text, /<title>Log It<\/title>/);
    assert.match((await call('/voice.js')).text, /export function createVoice/);
    assert.match((await call('/manifest.webmanifest')).text, /"display": "standalone"/);
    assert.equal((await call('/icon-180.png')).headers.get('content-type'), 'image/png');
    assert.equal((await call('/logfoo', { who: null })).status, 404);
  } finally { await new Promise((r) => server.close(r)); }
});

test('HTTP: with the agent off or failing, the transcript itself is the entry', async () => {
  const off = await serve({ LOGIT_AI_FAKE: '0', LOGIT_AI: '0' });
  try {
    assert.equal((await off.call('/api/me', { who: 'bob' })).json.ai, false);
    const a = await off.call('/api/entries', { method: 'POST', who: 'bob', body: { heard: 'um plain words' } });
    assert.equal(a.json.text, 'um plain words'); assert.equal(a.json.text_by, 'speech');
  } finally { await new Promise((r) => off.server.close(r)); }
  const { server } = await createApp({ DATABASE_URL: url, OPENROUTER_API_KEY: 'k' }, {
    fetch: async (u, o) => String(u).endsWith('/v1/me') ? new Response(JSON.stringify({ id: 'key_carol' })) : new Response('down', { status: 503 }),
    log: quiet,
  });
  await new Promise((r) => server.listen(0, r));
  try {
    const r = await fetch(`http://127.0.0.1:${server.address().port}/log/api/entries`, { method: 'POST', headers: { 'content-type': 'application/json', cookie: 'platform_token=carol' }, body: JSON.stringify({ heard: 'still saved' }) });
    const j = await r.json();
    assert.equal(r.status, 201); assert.equal(j.text, 'still saved'); assert.equal(j.text_by, 'speech');
  } finally { await new Promise((r) => server.close(r)); }
});
