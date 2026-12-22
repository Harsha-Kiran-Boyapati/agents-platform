function int(name: string, def: number): number {
  const raw = process.env[name];
  if (raw === undefined || raw === '') return def;
  const n = Number(raw);
  if (!Number.isInteger(n) || n <= 0) throw new Error(`${name} must be a positive integer`);
  return n;
}

export interface Config {
  databaseUrl: string;
  port: number;
  host: string;
  /** Signs per-store scoped tokens. Rotating it invalidates every outstanding token. */
  tokenSecret: string;
  /** Bearer token for /admin/* (creating orgs and API keys). Empty disables /admin. */
  adminToken: string;
  maxMemoryBytes: number;
  maxMemoriesPerStore: number;
  keepVersions: number;
  maxTokenTtlSeconds: number;
}

export function loadConfig(overrides: Partial<Config> = {}): Config {
  const cfg: Config = {
    databaseUrl: process.env.DATABASE_URL ?? '',
    port: int('PORT', 8080),
    host: process.env.HOST ?? '0.0.0.0',
    tokenSecret: process.env.TOKEN_SECRET ?? '',
    adminToken: process.env.ADMIN_TOKEN ?? '',
    maxMemoryBytes: int('MAX_MEMORY_BYTES', 256 * 1024),
    maxMemoriesPerStore: int('MAX_MEMORIES_PER_STORE', 10_000),
    keepVersions: int('KEEP_VERSIONS', 3),
    maxTokenTtlSeconds: int('MAX_TOKEN_TTL_SECONDS', 3600),
    ...overrides,
  };
  if (!cfg.databaseUrl) throw new Error('DATABASE_URL is required');
  if (cfg.tokenSecret.length < 32) throw new Error('TOKEN_SECRET must be at least 32 characters');
  return cfg;
}
