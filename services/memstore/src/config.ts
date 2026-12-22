import { createHmac } from 'node:crypto';

function int(name: string, def: number): number {
  const raw = process.env[name];
  if (raw === undefined || raw === '') return def;
  const n = Number(raw);
  if (!Number.isInteger(n) || n <= 0) throw new Error(`${name} must be a positive integer`);
  return n;
}

export interface Config {
  /** The memory store's own database. */
  databaseUrl: string;
  /** The platform's database, read only for its invite keys and logins. */
  platformDatabaseUrl: string;
  /** The platform's admin token. Also the root the scoped-token signing key is derived from. */
  platformApiToken: string;
  /** PLATFORM_ADMIN_EMAILS: Google sign-ins that count as the admin. */
  adminEmails: Set<string>;
  port: number;
  host: string;
  maxMemoryBytes: number;
  maxMemoriesPerStore: number;
  keepVersions: number;
  maxTokenTtlSeconds: number;
}

/** Signs per-store scoped tokens. Derived, so rotating PLATFORM_API_TOKEN revokes every scoped token too. */
export const tokenSecret = (cfg: Config) =>
  createHmac('sha256', cfg.platformApiToken).update('memstore scoped tokens v1').digest('hex');

export function parseEmails(raw: string | undefined): Set<string> {
  return new Set((raw ?? '').split(',').map((e) => e.trim().toLowerCase()).filter(Boolean));
}

export function loadConfig(overrides: Partial<Config> = {}): Config {
  const cfg: Config = {
    databaseUrl: process.env.DATABASE_URL ?? '',
    platformDatabaseUrl: process.env.PLATFORM_DATABASE_URL ?? '',
    platformApiToken: (process.env.PLATFORM_API_TOKEN ?? '').trim(),
    adminEmails: parseEmails(process.env.PLATFORM_ADMIN_EMAILS),
    port: int('PORT', 8080),
    host: process.env.HOST ?? '0.0.0.0',
    maxMemoryBytes: int('MAX_MEMORY_BYTES', 256 * 1024),
    maxMemoriesPerStore: int('MAX_MEMORIES_PER_STORE', 10_000),
    keepVersions: int('KEEP_VERSIONS', 3),
    maxTokenTtlSeconds: int('MAX_TOKEN_TTL_SECONDS', 3600),
    ...overrides,
  };
  if (!cfg.databaseUrl) throw new Error('DATABASE_URL is required');
  if (!cfg.platformDatabaseUrl) throw new Error('PLATFORM_DATABASE_URL is required');
  // Unlike the platform API, which is open when its token is unset, memory is private:
  // refuse to start rather than serve everyone's memories to anyone.
  if (!cfg.platformApiToken) throw new Error('PLATFORM_API_TOKEN is required');
  return cfg;
}
