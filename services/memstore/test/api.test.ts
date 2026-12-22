import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { setup, type Ctx } from './helpers.ts';

const sha = (s: string) => createHash('sha256').update(s, 'utf8').digest('hex');
let t: Ctx;
before(async () => { t = await setup({ keepVersions: 3, maxMemoryBytes: 1024, maxMemoriesPerStore: 5 }); });
after(async () => { await t.close(); });

async function newStore(name = 'Test store') {
  const r = await t.req('POST', '/v1/memory_stores', { name });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  return r.body;
}
async function newMemory(store: string, path: string, content: string) {
  const r = await t.req('POST', `/v1/memory_stores/${store}/memories`, { path, content });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  return r.body;
}

test('auth: missing, wrong and revoked keys are rejected with Anthropic-style errors', async () => {
  const none = await t.req('GET', '/v1/memory_stores', undefined, null);
  assert.equal(none.status, 401);
  assert.equal(none.body.type, 'error');
  assert.equal(none.body.error.type, 'authentication_error');
  assert.match(none.body.request_id, /^req_/);
  assert.equal((await t.req('GET', '/v1/memory_stores', undefined, 'plat_nope')).status, 401);
  assert.equal((await t.req('GET', '/v1/memory_stores', undefined, 'something-else')).status, 401);

  const k = await t.newKey();
  assert.equal((await t.req('GET', '/v1/memory_stores', undefined, k.secret)).status, 200);
  await t.revokeKey(k.id);
  assert.equal((await t.req('GET', '/v1/memory_stores', undefined, k.secret)).status, 401);
});

test('auth: the platform token, Bearer, the UI cookie and Google logins all work', async () => {
  const s = await newStore('mine');
  const bearer = await fetch(`${t.base}/v1/memory_stores/${s.id}`, { headers: { authorization: `Bearer ${t.key}` } });
  assert.equal(bearer.status, 200);
  const cookie = await fetch(`${t.base}/v1/memory_stores/${s.id}`, { headers: { cookie: `a=b; platform_token=${t.key}` } });
  assert.equal(cookie.status, 200);

  const login = await t.newLogin({ keyId: t.keyId });
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}`, undefined, login)).status, 200);
  const expired = await t.newLogin({ keyId: t.keyId }, -1);
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}`, undefined, expired)).status, 401);

  // The admin, by token or by an admin email's login, reaches every store and lists them all.
  const admin = await t.req('GET', `/v1/memory_stores/${s.id}`, undefined, 'platform-admin-token-for-tests');
  assert.equal(admin.status, 200);
  assert.equal(admin.body.owner, t.keyId);
  const adminLogin = await t.newLogin({ adminEmail: 'HK@example.com' });
  const all = await t.req('GET', '/v1/memory_stores?limit=100', undefined, adminLogin);
  assert.ok(all.body.data.some((x: any) => x.id === s.id));
  const notAdmin = await t.newLogin({ adminEmail: 'someone@example.com' });
  assert.equal((await t.req('GET', '/v1/memory_stores', undefined, notAdmin)).status, 401);

  const own = await t.req('POST', '/v1/memory_stores', { name: 'admin store' }, 'platform-admin-token-for-tests');
  assert.equal(own.body.owner, 'admin');
});

test('stores: create, retrieve, rename, list with paging, archive, delete', async () => {
  const s = await newStore('Coach users');
  assert.equal(s.type, 'memory_store');
  assert.match(s.id, /^memstore_01/);
  assert.equal(s.archived_at, null);
  assert.equal(s.last_sequence, 0);
  assert.equal('description' in s, false);

  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}`)).body.name, 'Coach users');
  const renamed = await t.req('POST', `/v1/memory_stores/${s.id}`, { name: 'Coach' });
  assert.equal(renamed.body.name, 'Coach');
  assert.equal((await t.req('POST', '/v1/memory_stores', { name: '' })).status, 400);

  for (let i = 0; i < 3; i++) await newStore(`page-${i}`);
  const seen = new Set<string>();
  let page: string | null = null;
  do {
    const r = await t.req('GET', `/v1/memory_stores?limit=2${page ? `&page=${page}` : ''}`);
    assert.ok(r.body.data.length <= 2);
    for (const x of r.body.data) seen.add(x.id);
    page = r.body.next_page;
  } while (page);
  assert.ok(seen.has(s.id));

  const arch = await t.req('POST', `/v1/memory_stores/${s.id}/archive`);
  assert.ok(arch.body.archived_at);
  const listed = await t.req('GET', '/v1/memory_stores?limit=100');
  assert.equal(listed.body.data.some((x: any) => x.id === s.id), false);
  const withArch = await t.req('GET', '/v1/memory_stores?limit=100&include_archived=true');
  assert.equal(withArch.body.data.some((x: any) => x.id === s.id), true);
  const w = await t.req('POST', `/v1/memory_stores/${s.id}/memories`, { path: '/a.md', content: 'x' });
  assert.equal(w.status, 409);
  assert.equal(w.body.error.type, 'conflict_error');

  const del = await t.req('DELETE', `/v1/memory_stores/${s.id}`);
  assert.deepEqual(del.body, { type: 'memory_store_deleted', id: s.id });
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}`)).status, 404);
});

test("owners can't see each other's stores", async () => {
  const s = await newStore();
  const other = await t.newKey();
  const r = await t.req('GET', `/v1/memory_stores/${s.id}`, undefined, other.secret);
  assert.equal(r.status, 404);
  assert.equal(r.body.error.type, 'not_found_error');
  const list = await t.req('GET', '/v1/memory_stores?limit=100', undefined, other.secret);
  assert.equal(list.body.data.length, 0);
  assert.equal((await t.req('DELETE', `/v1/memory_stores/${s.id}`, undefined, other.secret)).status, 404);
  const w = await t.req('POST', `/v1/memory_stores/${s.id}/memories`, { path: '/x.md', content: 'x' }, other.secret);
  assert.equal(w.status, 404);
});

test('memories: create, read, update with preconditions, rename keeps the ID', async () => {
  const s = await newStore();
  const m = await newMemory(s.id, '/prefs/formatting.md', 'Use tabs.');
  assert.equal(m.type, 'memory');
  assert.match(m.id, /^mem_01/);
  assert.equal(m.content, null, 'create defaults to view=basic');
  assert.equal(m.content_sha256, sha('Use tabs.'));
  assert.equal(m.content_size_bytes, 9);
  assert.equal(m.version, 1);
  assert.match(m.memory_version_id, /^memver_01/);

  const read = await t.req('GET', `/v1/memory_stores/${s.id}/memories/${m.id}`);
  assert.equal(read.body.content, 'Use tabs.', 'retrieve defaults to view=full');

  // Path conflict on create, in Anthropic's shape.
  const dup = await t.req('POST', `/v1/memory_stores/${s.id}/memories`, { path: '/prefs/formatting.md', content: 'x' });
  assert.equal(dup.status, 409);
  assert.equal(dup.body.error.type, 'memory_path_conflict_error');
  assert.equal(dup.body.error.conflicting_memory_id, m.id);
  assert.equal(dup.body.error.conflicting_path, '/prefs/formatting.md');

  // content_sha256 precondition (Anthropic's)
  const ok = await t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}?view=full`, {
    content: 'Use 2 spaces.', precondition: { type: 'content_sha256', content_sha256: sha('Use tabs.') },
  });
  assert.equal(ok.status, 200);
  assert.equal(ok.body.version, 2);
  assert.equal(ok.body.content, 'Use 2 spaces.');
  const stale = await t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}`, {
    content: 'clobber', precondition: { type: 'content_sha256', content_sha256: sha('Use tabs.') },
  });
  assert.equal(stale.status, 409);
  assert.equal(stale.body.error.type, 'memory_precondition_failed_error');
  assert.equal(stale.body.error.current_version, 2);

  // version precondition (extension), via PATCH too
  const v = await t.req('PATCH', `/v1/memory_stores/${s.id}/memories/${m.id}`, {
    content: 'Use 4 spaces.', precondition: { type: 'version', version: 2 },
  });
  assert.equal(v.status, 200);
  assert.equal(v.body.version, 3);
  const vStale = await t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}`, {
    content: 'x', precondition: { type: 'version', version: 2 },
  });
  assert.equal(vStale.status, 409);

  // Rename keeps the ID and history.
  const mv = await t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}`, { path: '/archive/formatting.md' });
  assert.equal(mv.body.id, m.id);
  assert.equal(mv.body.path, '/archive/formatting.md');
  assert.equal(mv.body.version, 4);
  const hist = await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions?memory_id=${m.id}`);
  assert.deepEqual(hist.body.data.map((x: any) => x.path), ['/archive/formatting.md', '/prefs/formatting.md', '/prefs/formatting.md']);

  // Rename onto an occupied path
  const other = await newMemory(s.id, '/other.md', 'o');
  const clash = await t.req('POST', `/v1/memory_stores/${s.id}/memories/${other.id}`, { path: '/archive/formatting.md' });
  assert.equal(clash.status, 409);
  assert.equal(clash.body.error.conflicting_memory_id, m.id);

  // A no-op update writes no version.
  const same = await t.req('POST', `/v1/memory_stores/${s.id}/memories/${other.id}`, { content: 'o' });
  assert.equal(same.body.version, 1);
});

test('memories: path and size validation', async () => {
  const s = await newStore();
  for (const path of ['no-slash.md', '/Upper.md', '/a//b.md', '/a/', '/../x', '/a b.md', '/', '/' + 'a/'.repeat(20) + 'x']) {
    const r = await t.req('POST', `/v1/memory_stores/${s.id}/memories`, { path, content: 'x' });
    assert.equal(r.status, 400, `expected 400 for ${path}`);
    assert.equal(r.body.error.type, 'invalid_request_error');
  }
  await newMemory(s.id, '/ok_1.2-3/x.md', '');
  const big = await t.req('POST', `/v1/memory_stores/${s.id}/memories`, { path: '/big.md', content: 'x'.repeat(1025) });
  assert.equal(big.status, 400);
  await newMemory(s.id, '/exact.md', 'é'.repeat(512)); // 1024 bytes
  const nul = await t.req('POST', `/v1/memory_stores/${s.id}/memories`, { path: '/nul.md', content: 'a\u0000b' });
  assert.equal(nul.status, 400);
});

test('memories: store cap', async () => {
  const s = await newStore();
  for (let i = 0; i < 5; i++) await newMemory(s.id, `/m${i}.md`, `${i}`);
  const r = await t.req('POST', `/v1/memory_stores/${s.id}/memories`, { path: '/m5.md', content: 'x' });
  assert.equal(r.status, 400);
  const list = await t.req('GET', `/v1/memory_stores/${s.id}/memories`);
  await t.req('DELETE', `/v1/memory_stores/${s.id}/memories/${list.body.data[0].id}`);
  await newMemory(s.id, '/m5.md', 'x');
});

test('memories: list with path_prefix, depth and paging', async () => {
  const s = await newStore();
  for (const p of ['/a.md', '/notes/todo.md', '/notes/b/deep.md', '/notes-archive/old.md', '/z.md']) await newMemory(s.id, p, p);

  const all = await t.req('GET', `/v1/memory_stores/${s.id}/memories`);
  assert.deepEqual(all.body.data.map((x: any) => x.path), ['/a.md', '/notes-archive/old.md', '/notes/b/deep.md', '/notes/todo.md', '/z.md']);
  assert.equal(all.body.data[0].content, null);

  const notes = await t.req('GET', `/v1/memory_stores/${s.id}/memories?path_prefix=/notes/&view=full`);
  assert.deepEqual(notes.body.data.map((x: any) => x.path), ['/notes/b/deep.md', '/notes/todo.md']);
  assert.equal(notes.body.data[1].content, '/notes/todo.md');

  const top = await t.req('GET', `/v1/memory_stores/${s.id}/memories?depth=1`);
  assert.deepEqual(top.body.data.map((x: any) => [x.type, x.path]), [
    ['memory', '/a.md'], ['memory_prefix', '/notes-archive/'], ['memory_prefix', '/notes/'], ['memory', '/z.md'],
  ]);
  const sub = await t.req('GET', `/v1/memory_stores/${s.id}/memories?depth=1&path_prefix=/notes/`);
  assert.deepEqual(sub.body.data.map((x: any) => [x.type, x.path]), [['memory_prefix', '/notes/b/'], ['memory', '/notes/todo.md']]);

  const paths: string[] = [];
  let page: string | null = null;
  do {
    const r = await t.req('GET', `/v1/memory_stores/${s.id}/memories?depth=1&limit=1${page ? `&page=${page}` : ''}`);
    paths.push(...r.body.data.map((x: any) => x.path));
    page = r.body.next_page;
  } while (page);
  assert.deepEqual(paths, ['/a.md', '/notes-archive/', '/notes/', '/z.md']);

  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}/memories?path_prefix=/notes`)).status, 400);
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}/memories?depth=2`)).status, 400);
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}/memories?view=full&limit=21`)).status, 400);
});

test('versions: kept per memory, readable by number, pruned past the limit', async () => {
  const s = await newStore();
  const m = await newMemory(s.id, '/v.md', 'v1');
  for (let i = 2; i <= 6; i++) {
    await t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}`, { content: `v${i}` });
  }
  const hist = await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions?memory_id=${m.id}&view=full`);
  assert.deepEqual(hist.body.data.map((x: any) => [x.version, x.content, x.operation]), [
    [6, 'v6', 'modified'], [5, 'v5', 'modified'], [4, 'v4', 'modified'],
  ]);
  assert.equal(hist.body.data[0].type, 'memory_version');
  assert.deepEqual(hist.body.data[0].created_by, { type: 'api_actor', api_key_id: hist.body.data[0].created_by.api_key_id });

  const v4 = await t.req('GET', `/v1/memory_stores/${s.id}/memories/${m.id}?version=4`);
  assert.equal(v4.body.content, 'v4');
  assert.equal(v4.body.version, 4);
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}/memories/${m.id}?version=2`)).status, 404);
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}/memories/${m.id}?version=9`)).status, 404);

  const one = await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions/${hist.body.data[1].id}`);
  assert.equal(one.body.content, 'v5', 'retrieve version defaults to view=full');
});

test('delete: preconditions, deleted version kept, path reusable with a new ID', async () => {
  const s = await newStore();
  const m = await newMemory(s.id, '/d.md', 'bye');
  const bad = await t.req('DELETE', `/v1/memory_stores/${s.id}/memories/${m.id}?expected_content_sha256=${sha('nope')}`);
  assert.equal(bad.status, 409);
  const badV = await t.req('DELETE', `/v1/memory_stores/${s.id}/memories/${m.id}?expected_version=7`);
  assert.equal(badV.status, 409);
  const ok = await t.req('DELETE', `/v1/memory_stores/${s.id}/memories/${m.id}?expected_content_sha256=${sha('bye')}`);
  assert.deepEqual(ok.body, { type: 'memory_deleted', id: m.id });
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}/memories/${m.id}`)).status, 404);

  const hist = await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions?memory_id=${m.id}`);
  assert.deepEqual(hist.body.data.map((x: any) => x.operation), ['deleted', 'created']);
  assert.equal(hist.body.data[0].content_sha256, null);
  const again = await newMemory(s.id, '/d.md', 'hello again');
  assert.notEqual(again.id, m.id);
});

test('redact: clears content but keeps the audit trail; head cannot be redacted', async () => {
  const s = await newStore();
  const m = await newMemory(s.id, '/secret.md', 'api key oops');
  const head = (await t.req('GET', `/v1/memory_stores/${s.id}/memories/${m.id}`)).body.memory_version_id;
  assert.equal((await t.req('POST', `/v1/memory_stores/${s.id}/memory_versions/${head}/redact`, {})).status, 409);
  await t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}`, { content: 'clean' });
  const r = await t.req('POST', `/v1/memory_stores/${s.id}/memory_versions/${head}/redact`, {});
  assert.equal(r.status, 200);
  assert.ok(r.body.redacted_at);
  assert.equal(r.body.path, null);
  assert.equal(r.body.content_sha256, null);
  assert.equal(r.body.redacted_by.type, 'api_actor');
  const full = await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions/${head}`);
  assert.equal(full.body.content, null);
  assert.equal(full.body.operation, 'created');
});

test('changes feed: sequence ticks on every write; asc + sequence[gt] returns what changed', async () => {
  const s = await newStore();
  const a = await newMemory(s.id, '/a.md', '1');
  const b = await newMemory(s.id, '/b.md', '1');
  const mark = (await t.req('GET', `/v1/memory_stores/${s.id}`)).body.last_sequence;
  assert.equal(mark, 2);
  await t.req('POST', `/v1/memory_stores/${s.id}/memories/${a.id}`, { content: '2' });
  await t.req('DELETE', `/v1/memory_stores/${s.id}/memories/${b.id}`);
  const ch = await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions?order=asc&sequence[gt]=${mark}`);
  assert.deepEqual(ch.body.data.map((x: any) => [x.sequence, x.memory_id, x.operation]), [
    [3, a.id, 'modified'], [4, b.id, 'deleted'],
  ]);
  const p1 = await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions?order=asc&limit=1`);
  const p2 = await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions?order=asc&limit=1&page=${p1.body.next_page}`);
  assert.equal(p2.body.data[0].sequence, 2);
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions?order=desc&page=${p1.body.next_page}`)).status, 400);
});

test('scoped tokens: limited to one store, read-only enforced, expire', async () => {
  const s = await newStore();
  const other = await newStore();
  const m = await newMemory(s.id, '/t.md', 'hi');
  const ro = (await t.req('POST', `/v1/memory_stores/${s.id}/tokens`, { access: 'read_only', expires_in: 60 })).body;
  assert.equal(ro.type, 'memory_store_token');
  assert.match(ro.token, /^mst_/);
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}/memories/${m.id}`, undefined, ro.token)).body.content, 'hi');
  const w = await t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}`, { content: 'x' }, ro.token);
  assert.equal(w.status, 403);
  assert.equal(w.body.error.type, 'permission_error');
  assert.equal((await t.req('GET', `/v1/memory_stores/${other.id}`, undefined, ro.token)).status, 403);
  assert.equal((await t.req('GET', '/v1/memory_stores', undefined, ro.token)).status, 403);
  assert.equal((await t.req('POST', `/v1/memory_stores/${s.id}/tokens`, {}, ro.token)).status, 403);

  const rw = (await t.req('POST', `/v1/memory_stores/${s.id}/tokens`, { expires_in: 60 })).body;
  assert.equal(rw.access, 'read_write');
  assert.equal((await t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}`, { content: 'x' }, rw.token)).status, 200);
  assert.equal((await t.req('DELETE', `/v1/memory_stores/${s.id}`, undefined, rw.token)).status, 403);

  const tampered = rw.token.slice(0, -2) + (rw.token.endsWith('AA') ? 'BB' : 'AA');
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}`, undefined, tampered)).status, 401);
  const short = (await t.req('POST', `/v1/memory_stores/${s.id}/tokens`, { expires_in: 1 })).body;
  await new Promise((r) => setTimeout(r, 1100));
  const exp = await t.req('GET', `/v1/memory_stores/${s.id}`, undefined, short.token);
  assert.equal(exp.status, 401);
  assert.match(exp.body.error.message, /expired/);
  assert.equal((await t.req('POST', `/v1/memory_stores/${s.id}/tokens`, { expires_in: 99999 })).status, 400);

  // Revoking the platform key that minted a token kills the token.
  const k = await t.newKey();
  const ks = (await t.req('POST', '/v1/memory_stores', { name: 'k' }, k.secret)).body;
  const kt = (await t.req('POST', `/v1/memory_stores/${ks.id}/tokens`, {}, k.secret)).body.token;
  assert.equal((await t.req('GET', `/v1/memory_stores/${ks.id}`, undefined, kt)).status, 200);
  await t.revokeKey(k.id);
  assert.equal((await t.req('GET', `/v1/memory_stores/${ks.id}`, undefined, kt)).status, 401);

  // An admin-minted token for someone's store reaches that store only.
  const at = (await t.req('POST', `/v1/memory_stores/${s.id}/tokens`, { access: 'read_only' }, 'platform-admin-token-for-tests')).body.token;
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}`, undefined, at)).status, 200);
  assert.equal((await t.req('GET', `/v1/memory_stores/${other.id}`, undefined, at)).status, 403);
});

test('concurrency: of 20 writers holding the same version, exactly one wins', async () => {
  const s = await newStore();
  const m = await newMemory(s.id, '/race.md', 'start');
  const results = await Promise.all(Array.from({ length: 20 }, (_, i) =>
    t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}`, { content: `writer ${i}`, precondition: { type: 'version', version: 1 } })));
  const statuses = results.map((r) => r.status).sort();
  assert.equal(statuses.filter((x) => x === 200).length, 1);
  assert.equal(statuses.filter((x) => x === 409).length, 19);

  // 20 parallel creates at one path: one wins, the rest get a path conflict.
  const creates = await Promise.all(Array.from({ length: 20 }, (_, i) =>
    t.req('POST', `/v1/memory_stores/${s.id}/memories`, { path: '/same.md', content: `${i}` })));
  assert.equal(creates.filter((r) => r.status === 200).length, 1);
  assert.ok(creates.filter((r) => r.status !== 200).every((r) => r.body.error.type === 'memory_path_conflict_error'));

  // Unconditional parallel writes all land, and sequences stay gapless.
  const many = await Promise.all(Array.from({ length: 20 }, (_, i) =>
    t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}`, { content: `free ${i}` })));
  assert.ok(many.every((r) => r.status === 200));
  const store = (await t.req('GET', `/v1/memory_stores/${s.id}`)).body;
  const seqs = (await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions?order=asc&limit=100`)).body.data.map((x: any) => x.sequence);
  assert.equal(store.last_sequence, 1 + 1 + 1 + 20);
  assert.equal(new Set(seqs).size, seqs.length);
});

test('unknown routes return a not_found_error envelope', async () => {
  const r = await t.req('GET', '/v1/nothing');
  assert.equal(r.status, 404);
  assert.equal(r.body.error.type, 'not_found_error');
});

test('the calls the platform UI makes: encoded prefix, memory_count, version-checked edit', async () => {
  const s = await newStore('ui');
  const m = await newMemory(s.id, '/notes/a.md', 'one');
  await newMemory(s.id, '/notes/deep/b.md', 'two');
  const list = await t.req('GET', `/v1/memory_stores/${s.id}/memories?depth=1&path_prefix=${encodeURIComponent('/notes/')}&limit=100`);
  assert.deepEqual(list.body.data.map((x: any) => x.path), ['/notes/a.md', '/notes/deep/']);
  assert.equal((await t.req('GET', `/v1/memory_stores/${s.id}`)).body.memory_count, 2);
  const ed = await t.req('POST', `/v1/memory_stores/${s.id}/memories/${m.id}?view=full`, { content: 'one!', precondition: { type: 'version', version: 1 } });
  assert.equal(ed.body.content, 'one!');
  const vs = await t.req('GET', `/v1/memory_stores/${s.id}/memory_versions?memory_id=${encodeURIComponent(m.id)}&limit=100`);
  assert.deepEqual(vs.body.data.map((v: any) => v.version), [2, 1]);
});
