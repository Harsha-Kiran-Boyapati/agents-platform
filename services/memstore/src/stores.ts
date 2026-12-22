import type { Client } from './db.ts';
import type { Principal } from './auth.ts';
import { requireStoreAccess } from './auth.ts';
import { ApiError, notFound } from './errors.ts';

/**
 * Loads a store the caller may reach: their own, or any store for the admin. Someone else's
 * store is a 404, so its existence isn't revealed. With lock=true the row is locked, which
 * serializes writes per store.
 */
export async function loadStore(c: Client, p: Principal, storeId: string, opts: { write: boolean; lock?: boolean }) {
  const { rows } = await c.query(
    `SELECT * FROM memory_stores WHERE id = $1 AND ($2::boolean OR owner = $3) ${opts.lock ? 'FOR UPDATE' : ''}`,
    [storeId, p.admin && !p.scope, p.owner],
  );
  if (!rows.length) throw notFound('memory store');
  requireStoreAccess(p, storeId, opts.write);
  return rows[0];
}

export function assertWritable(store: any) {
  if (store.archived_at) throw new ApiError('conflict_error', 'this memory store is archived and read-only');
}
