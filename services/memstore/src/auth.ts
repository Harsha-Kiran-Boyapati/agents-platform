import { createHmac, timingSafeEqual } from 'node:crypto';
import type { FastifyRequest } from 'fastify';
import type { Pool } from './db.ts';
import { ApiError } from './errors.ts';
import { randomBase62, sha256Hex, newId } from './ids.ts';

export type Access = 'read_only' | 'read_write';

/** Who is calling. An org key reaches every store in its org; a scoped token reaches one store. */
export interface Principal {
  orgId: string;
  apiKeyId: string; // for scoped tokens: the key that minted it
  scope: { storeId: string; access: Access; expiresAt: Date } | null;
}

declare module 'fastify' {
  interface FastifyRequest {
    principal?: Principal;
  }
}

export const ORG_KEY_PREFIX = 'msk_';
export const TOKEN_PREFIX = 'mst_';

export function credentialFrom(req: FastifyRequest): string | null {
  const x = req.headers['x-api-key'];
  if (typeof x === 'string' && x) return x;
  const h = req.headers.authorization;
  if (typeof h === 'string' && h.toLowerCase().startsWith('bearer ')) return h.slice(7).trim();
  return null;
}

export async function createApiKey(pool: Pool, orgId: string, name = '') {
  const key = ORG_KEY_PREFIX + randomBase62(40);
  const id = newId('apikey');
  const { rows } = await pool.query(
    `INSERT INTO api_keys (id, org_id, name, key_hash, key_hint) VALUES ($1,$2,$3,$4,$5)
     RETURNING id, org_id, name, key_hint, created_at, revoked_at`,
    [id, orgId, name, sha256Hex(key), key.slice(-4)],
  );
  return { key, record: rows[0] };
}

interface TokenClaims {
  v: 1;
  org: string;
  kid: string;
  store: string;
  acc: Access;
  exp: number; // unix seconds
}

const sign = (secret: string, payload: string) =>
  createHmac('sha256', secret).update(payload).digest('base64url');

export function mintToken(secret: string, claims: Omit<TokenClaims, 'v'>): string {
  const payload = Buffer.from(JSON.stringify({ v: 1, ...claims })).toString('base64url');
  return `${TOKEN_PREFIX}${payload}.${sign(secret, payload)}`;
}

function verifyToken(secret: string, token: string): TokenClaims {
  const body = token.slice(TOKEN_PREFIX.length);
  const dot = body.indexOf('.');
  const bad = new ApiError('authentication_error', 'invalid token');
  if (dot < 0) throw bad;
  const payload = body.slice(0, dot);
  const sig = Buffer.from(body.slice(dot + 1));
  const want = Buffer.from(sign(secret, payload));
  if (sig.length !== want.length || !timingSafeEqual(sig, want)) throw bad;
  let claims: TokenClaims;
  try {
    claims = JSON.parse(Buffer.from(payload, 'base64url').toString('utf8'));
  } catch {
    throw bad;
  }
  if (claims.v !== 1) throw bad;
  if (claims.exp * 1000 <= Date.now()) throw new ApiError('authentication_error', 'token has expired');
  return claims;
}

export async function authenticate(pool: Pool, secret: string, credential: string | null): Promise<Principal> {
  if (!credential) {
    throw new ApiError('authentication_error', 'missing credential: send x-api-key or Authorization: Bearer');
  }
  if (credential.startsWith(TOKEN_PREFIX)) {
    const c = verifyToken(secret, credential);
    // A revoked parent key kills its tokens too.
    const { rows } = await pool.query('SELECT 1 FROM api_keys WHERE id = $1 AND revoked_at IS NULL', [c.kid]);
    if (!rows.length) throw new ApiError('authentication_error', 'the key that issued this token was revoked');
    return { orgId: c.org, apiKeyId: c.kid, scope: { storeId: c.store, access: c.acc, expiresAt: new Date(c.exp * 1000) } };
  }
  if (credential.startsWith(ORG_KEY_PREFIX)) {
    const { rows } = await pool.query(
      'SELECT id, org_id FROM api_keys WHERE key_hash = $1 AND revoked_at IS NULL',
      [sha256Hex(credential)],
    );
    if (rows.length) return { orgId: rows[0].org_id, apiKeyId: rows[0].id, scope: null };
  }
  throw new ApiError('authentication_error', 'invalid API key');
}

/** Enforces a scoped token's limits for a request on one store. */
export function requireStoreAccess(p: Principal, storeId: string, write: boolean) {
  if (!p.scope) return;
  if (p.scope.storeId !== storeId) throw new ApiError('permission_error', 'this token is scoped to another memory store');
  if (write && p.scope.access !== 'read_write') throw new ApiError('permission_error', 'this token is read-only');
}

/** Org-level operations (listing, creating, archiving, deleting stores; minting tokens) need an org key. */
export function requireOrgKey(p: Principal) {
  if (p.scope) throw new ApiError('permission_error', 'this operation needs an org API key, not a scoped token');
}
