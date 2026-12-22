// Drives this service with Anthropic's own TypeScript SDK, pointed at our base URL,
// to check that the wire format matches closely enough for existing client code.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import Anthropic from '@anthropic-ai/sdk';
import { setup, type Ctx } from './helpers.ts';

let t: Ctx;
let client: Anthropic;
before(async () => {
  t = await setup();
  client = new Anthropic({ apiKey: t.key, baseURL: t.base, maxRetries: 0 });
});
after(async () => { await t.close(); });

test('the Anthropic SDK works against this service unchanged', async () => {
  const store = await client.beta.memoryStores.create({ name: 'User Preferences' });
  assert.match(store.id, /^memstore_/);

  const mem = await client.beta.memoryStores.memories.create(store.id, {
    path: '/preferences/formatting.md',
    content: 'Always use tabs, not spaces.',
  });
  const got = await client.beta.memoryStores.memories.retrieve(mem.id, { memory_store_id: store.id });
  assert.equal(got.content, 'Always use tabs, not spaces.');

  await client.beta.memoryStores.memories.update(mem.id, {
    memory_store_id: store.id,
    content: 'CORRECTED: 2-space indentation.',
    precondition: { type: 'content_sha256', content_sha256: got.content_sha256 },
  });

  // A stale precondition surfaces as the SDK's ConflictError (409).
  await assert.rejects(
    client.beta.memoryStores.memories.update(mem.id, {
      memory_store_id: store.id,
      content: 'clobber',
      precondition: { type: 'content_sha256', content_sha256: got.content_sha256 },
    }),
    (e: any) => e instanceof Anthropic.ConflictError && (e.error as any)?.error?.type === 'memory_precondition_failed_error',
  );

  await client.beta.memoryStores.memories.create(store.id, { path: '/preferences/tone.md', content: 'Warm.' });
  await client.beta.memoryStores.memories.create(store.id, { path: '/projects/coach/notes.md', content: 'n' });
  const items: string[] = [];
  for await (const m of client.beta.memoryStores.memories.list(store.id, { path_prefix: '/', depth: 1, limit: 1 })) {
    items.push(`${m.type}:${m.path}`);
  }
  assert.deepEqual(items, ['memory_prefix:/preferences/', 'memory_prefix:/projects/']);

  const versions: string[] = [];
  for await (const v of client.beta.memoryStores.memoryVersions.list(store.id, { memory_id: mem.id })) {
    versions.push(v.operation);
  }
  assert.deepEqual(versions, ['modified', 'created']);

  const stores: string[] = [];
  for await (const s of client.beta.memoryStores.list()) stores.push(s.id);
  assert.ok(stores.includes(store.id));

  const del = await client.beta.memoryStores.memories.delete(mem.id, { memory_store_id: store.id });
  assert.equal(del.type, 'memory_deleted');
  await assert.rejects(
    client.beta.memoryStores.memories.retrieve(mem.id, { memory_store_id: store.id }),
    (e: any) => e instanceof Anthropic.NotFoundError,
  );

  const archived = await client.beta.memoryStores.archive(store.id);
  assert.ok(archived.archived_at);
  const gone = await client.beta.memoryStores.delete(store.id);
  assert.equal(gone.type, 'memory_store_deleted');
});
