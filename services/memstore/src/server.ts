import { loadConfig } from './config.ts';
import { createPool, ensureDatabase, migrate } from './db.ts';
import { buildApp } from './app.ts';

const cfg = loadConfig();
const created = await ensureDatabase(cfg.databaseUrl);
const pool = createPool(cfg.databaseUrl);
const platform = createPool(cfg.platformDatabaseUrl, 3);
const applied = await migrate(pool);
const app = buildApp(cfg, pool, platform);
if (created) app.log.info('created the database');
if (applied.length) app.log.info({ applied }, 'applied migrations');
await app.listen({ port: cfg.port, host: cfg.host });

for (const sig of ['SIGINT', 'SIGTERM'] as const) {
  process.on(sig, async () => {
    await app.close();
    await pool.end();
    await platform.end();
    process.exit(0);
  });
}
