// Usage: DATABASE_URL=... node scripts/create-org.ts "Org name"
import { createPool, migrate } from '../src/db.ts';
import { createApiKey } from '../src/auth.ts';
import { newId } from '../src/ids.ts';

const name = process.argv[2];
if (!name) throw new Error('usage: node scripts/create-org.ts "Org name"');
const pool = createPool(process.env.DATABASE_URL ?? '');
await migrate(pool);
const id = newId('org');
await pool.query('INSERT INTO orgs (id, name) VALUES ($1, $2)', [id, name]);
const { key } = await createApiKey(pool, id, 'default');
console.log(JSON.stringify({ org_id: id, api_key: key }, null, 2));
await pool.end();
