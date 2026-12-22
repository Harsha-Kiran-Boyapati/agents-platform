import { test } from 'node:test';
import assert from 'node:assert/strict';
import pg from 'pg';
import { randomBytes } from 'node:crypto';
import { ensureDatabase } from '../src/db.ts';

const ADMIN_URL = process.env.TEST_DATABASE_URL ?? 'postgres://memstore:memstore@localhost:5432/postgres';

test('ensureDatabase creates a missing database once, then leaves it alone', async () => {
  const name = `memstore_ensure_${randomBytes(4).toString('hex')}`;
  const url = new URL(ADMIN_URL);
  url.pathname = `/${name}`;
  assert.equal(await ensureDatabase(url.toString()), true);
  assert.equal(await ensureDatabase(url.toString()), false);
  const c = new pg.Client({ connectionString: ADMIN_URL });
  await c.connect();
  await c.query(`DROP DATABASE ${name}`);
  await c.end();
});
