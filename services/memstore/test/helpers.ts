import pg from 'pg';
import { randomBytes } from 'node:crypto';
import { loadConfig, type Config } from '../src/config.ts';
import { createPool, migrate, type Pool } from '../src/db.ts';
import { buildApp } from '../src/app.ts';

process.env.NODE_ENV = 'test';

// Points at a Postgres server where the user may create databases. Each test file gets a fresh database.
const ADMIN_URL = process.env.TEST_DATABASE_URL ?? 'postgres://memstore:memstore@localhost:5432/postgres';
export const ADMIN_TOKEN = 'admin-test-token';

export interface Ctx {
  base: string;
  key: string;
  orgId: string;
  pool: Pool;
  cfg: Config;
  req: (method: string, path: string, body?: unknown, cred?: string | null) => Promise<{ status: number; body: any }>;
  newOrg: () => Promise<{ orgId: string; key: string }>;
  close: () => Promise<void>;
}

export async function setup(overrides: Partial<Config> = {}): Promise<Ctx> {
  const dbName = `memstore_test_${randomBytes(6).toString('hex')}`;
  const admin = new pg.Client({ connectionString: ADMIN_URL });
  await admin.connect();
  await admin.query(`CREATE DATABASE ${dbName}`);
  await admin.end();
  const url = new URL(ADMIN_URL);
  url.pathname = `/${dbName}`;

  const cfg = loadConfig({
    databaseUrl: url.toString(),
    tokenSecret: 'test-secret-test-secret-test-secret-1234',
    adminToken: ADMIN_TOKEN,
    ...overrides,
  });
  const pool = createPool(cfg.databaseUrl);
  await migrate(pool);
  const app = buildApp(cfg, pool);
  await app.listen({ port: 0, host: '127.0.0.1' });
  const addr = app.server.address();
  const base = `http://127.0.0.1:${typeof addr === 'object' && addr ? addr.port : 0}`;

  const rawReq = async (method: string, path: string, body: unknown, cred: string | null) => {
    const headers: Record<string, string> = {};
    if (cred) headers['x-api-key'] = cred;
    if (body !== undefined) headers['content-type'] = 'application/json';
    const r = await fetch(base + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    const text = await r.text();
    return { status: r.status, body: text ? JSON.parse(text) : null };
  };

  const newOrg = async () => {
    const r = await rawReq('POST', '/admin/orgs', { name: 'Test org' }, ADMIN_TOKEN);
    if (r.status !== 200) throw new Error(`create org failed: ${JSON.stringify(r.body)}`);
    return { orgId: r.body.org.id as string, key: r.body.api_key.key as string };
  };
  const { orgId, key } = await newOrg();

  return {
    base, key, orgId, pool, cfg, newOrg,
    req: (method, path, body, cred = key) => rawReq(method, path, body, cred),
    close: async () => {
      await app.close();
      await pool.end();
      const a = new pg.Client({ connectionString: ADMIN_URL });
      await a.connect();
      await a.query(`DROP DATABASE IF EXISTS ${dbName} WITH (FORCE)`);
      await a.end();
    },
  };
}
