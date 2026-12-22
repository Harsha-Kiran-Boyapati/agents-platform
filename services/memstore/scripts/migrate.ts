import { createPool, migrate } from '../src/db.ts';

const pool = createPool(process.env.DATABASE_URL ?? '');
console.log('applied:', await migrate(pool));
await pool.end();
