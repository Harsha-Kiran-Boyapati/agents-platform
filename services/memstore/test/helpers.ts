import pg from 'pg';
import { randomBytes, createHash } from 'node:crypto';
import { loadConfig, type Config } from '../src/config.ts';
import { createPool, migrate, type Pool } from '../src/db.ts';
import { buildApp } from '../src/app.ts';

process.env.NODE_ENV = 'test';

// A Postgres server where the user may create databases. Each test file gets two fresh ones:
// the memory store's, and a stand-in for the platform's with just the tables auth reads.
const ADMIN_URL = process.env.TEST_DATABASE_URL ?? 'postgres://memstore:memstore@localhost:5432/postgres';
export const PLATFORM_TOKEN = 'platform-admin-token-for-tests';
export const ADMIN_EMAIL = 'hk@example.com';

// The columns of the platform's store/schema.sql that the memory store reads.
const PLATFORM_SCHEMA = `
CREATE TABLE api_keys (
  id text PRIMARY KEY, label text NOT NULL, key_hash text UNIQUE, email text,
  spend_cap_cents integer NOT NULL DEFAULT 100, created_at timestamptz NOT NULL DEFAULT now(), revoked_at timestamptz);
CREATE TABLE logins (
  token_hash text PRIMARY KEY, key_id text REFERENCES api_keys(id) ON DELETE CASCADE, admin_email text,
  created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL);`;

const sha = (s: string) => createHash('sha256').update(s).digest('hex');
const rand = () => randomBytes(16).toString('base64url');

export interface Ctx {
  base: string;
  /** A platform invite key (plat_...) and its id. */
  key: string;
  keyId: string;
  pool: Pool;
  platform: Pool;
  cfg: Config;
  req: (method: string, path: string, body?: unknown, cred?: string | null) => Promise<{ status: number; body: any }>;
  newKey: () => Promise<{ id: string; secret: string }>;
  revokeKey: (id: string) => Promise<void>;
  newLogin: (who: { keyId?: string; adminEmail?: string }, expiresInSeconds?: number) => Promise<string>;
  close: () => Promise<void>;
}

async function createDb(prefix: string): Promise<{ name: string; url: string }> {
  const name = `${prefix}_${randomBytes(6).toString('hex')}`;
  const admin = new pg.Client({ connectionString: ADMIN_URL });
  await admin.connect();
  await admin.query(`CREATE DATABASE ${name}`);
  await admin.end();
  const url = new URL(ADMIN_URL);
  url.pathname = `/${name}`;
  return { name, url: url.toString() };
}

export async function setup(overrides: Partial<Config> = {}): Promise<Ctx> {
  const mem = await createDb('memstore_test');
  const plat = await createDb('platform_test');
  const cfg = loadConfig({
    databaseUrl: mem.url,
    platformDatabaseUrl: plat.url,
    platformApiToken: PLATFORM_TOKEN,
    adminEmails: new Set([ADMIN_EMAIL]),
    ...overrides,
  });
  const pool = createPool(cfg.databaseUrl);
  const platform = createPool(cfg.platformDatabaseUrl, 3);
  await platform.query(PLATFORM_SCHEMA);
  await migrate(pool);
  const app = buildApp(cfg, pool, platform);
  await app.listen({ port: 0, host: '127.0.0.1' });
  const addr = app.server.address();
  const base = `http://127.0.0.1:${typeof addr === 'object' && addr ? addr.port : 0}`;

  const newKey = async () => {
    const id = `key_${randomBytes(11).toString('hex')}`;
    const secret = `plat_${rand()}`;
    await platform.query('INSERT INTO api_keys (id, label, key_hash) VALUES ($1, $2, $3)', [id, 'test', sha(secret)]);
    return { id, secret };
  };
  const { id: keyId, secret: key } = await newKey();

  return {
    base, key, keyId, pool, platform, cfg, newKey,
    revokeKey: async (id) => { await platform.query('UPDATE api_keys SET revoked_at = now() WHERE id = $1', [id]); },
    newLogin: async (who, expiresIn = 3600) => {
      const secret = `sess_${rand()}`;
      await platform.query(
        `INSERT INTO logins (token_hash, key_id, admin_email, expires_at) VALUES ($1, $2, $3, now() + make_interval(secs => $4))`,
        [sha(secret), who.keyId ?? null, who.adminEmail ?? null, expiresIn]);
      return secret;
    },
    req: async (method, path, body, cred = key) => {
      const headers: Record<string, string> = {};
      if (cred) headers['x-api-key'] = cred;
      if (body !== undefined) headers['content-type'] = 'application/json';
      const r = await fetch(base + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
      const text = await r.text();
      return { status: r.status, body: text ? JSON.parse(text) : null };
    },
    close: async () => {
      await app.close();
      await pool.end();
      await platform.end();
      const a = new pg.Client({ connectionString: ADMIN_URL });
      await a.connect();
      for (const db of [mem.name, plat.name]) await a.query(`DROP DATABASE IF EXISTS ${db} WITH (FORCE)`);
      await a.end();
    },
  };
}
