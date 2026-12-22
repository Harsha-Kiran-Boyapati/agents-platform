// Who is calling. The memory store has no keys of its own: it accepts the platform's.
//
//   PLATFORM_API_TOKEN   -> the admin, who reaches every store
//   plat_... invite key  -> that person (the key's id is the owner of what they create)
//   sess_... login       -> whoever that Google sign-in belongs to (a key, or an admin email)
//   mst_... scoped token -> ext: one store, read_only or read_write, minted by one of the above
//
// Keys and logins are read from the platform's own tables, the same rows and the same
// SHA-256 hashes the platform API checks, so revoking a key there revokes it here.
import { createHmac, timingSafeEqual } from 'node:crypto';
import type { FastifyRequest } from 'fastify';
import type { Pool } from './db.ts';
import { tokenSecret, type Config } from './config.ts';
import { ApiError } from './errors.ts';
import { sha256Hex } from './ids.ts';

export type Access = 'read_only' | 'read_write';

export const ADMIN = 'admin';

export interface Principal {
  /** Whose stores these are: a platform key id, or 'admin'. */
  owner: string;
  admin: boolean;
  /** Who made the call: the key id or 'admin'. For a scoped token, who minted it. */
  by: string;
  scope: { storeId: string; access: Access; expiresAt: Date } | null;
}

declare module 'fastify' {
  interface FastifyRequest {
    principal?: Principal;
  }
}

const PLATFORM_KEY_PREFIX = 'plat_';
const LOGIN_PREFIX = 'sess_';
export const TOKEN_PREFIX = 'mst_';
const COOKIE = 'platform_token';

/** x-api-key (what Anthropic's SDKs send), Authorization: Bearer, or the platform UI's cookie. */
export function credentialFrom(req: FastifyRequest): string | null {
  const x = req.headers['x-api-key'];
  if (typeof x === 'string' && x.trim()) return x.trim();
  const h = req.headers.authorization;
  if (typeof h === 'string' && h.toLowerCase().startsWith('bearer ') && h.slice(7).trim()) return h.slice(7).trim();
  const cookie = req.headers.cookie;
  if (typeof cookie === 'string') {
    for (const part of cookie.split(';')) {
      const [k, ...v] = part.trim().split('=');
      if (k === COOKIE && v.length) return decodeURIComponent(v.join('='));
    }
  }
  return null;
}

interface TokenClaims {
  v: 1;
  own: string; // owner of the store
  by: string; // principal that minted it: key id or 'admin', re-checked on every use
  store: string;
  acc: Access;
  exp: number; // unix seconds
}

const sign = (secret: string, payload: string) => createHmac('sha256', secret).update(payload).digest('base64url');

export function mintToken(cfg: Config, claims: Omit<TokenClaims, 'v'>): string {
  const payload = Buffer.from(JSON.stringify({ v: 1, ...claims })).toString('base64url');
  return `${TOKEN_PREFIX}${payload}.${sign(tokenSecret(cfg), payload)}`;
}

function verifyToken(cfg: Config, token: string): TokenClaims {
  const body = token.slice(TOKEN_PREFIX.length);
  const dot = body.indexOf('.');
  const bad = new ApiError('authentication_error', 'invalid token');
  if (dot < 0) throw bad;
  const payload = body.slice(0, dot);
  const sig = Buffer.from(body.slice(dot + 1));
  const want = Buffer.from(sign(tokenSecret(cfg), payload));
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

const same = (a: string, b: string) => {
  const x = Buffer.from(a);
  const y = Buffer.from(b);
  return x.length === y.length && timingSafeEqual(x, y);
};

async function liveKey(platform: Pool, keyId: string): Promise<boolean> {
  const { rows } = await platform.query('SELECT 1 FROM api_keys WHERE id = $1 AND revoked_at IS NULL', [keyId]);
  return rows.length > 0;
}

/** The platform principal behind a key or login, or null. Mirrors store/keys.py resolve(). */
async function resolvePlatform(cfg: Config, platform: Pool, secret: string): Promise<{ owner: string; admin: boolean } | null> {
  if (same(secret, cfg.platformApiToken)) return { owner: ADMIN, admin: true };
  if (secret.startsWith(LOGIN_PREFIX)) {
    const { rows } = await platform.query(
      `SELECT l.key_id, l.admin_email, k.revoked_at
       FROM logins l LEFT JOIN api_keys k ON k.id = l.key_id
       WHERE l.token_hash = $1 AND l.expires_at > now()`,
      [sha256Hex(secret)],
    );
    const r = rows[0];
    if (!r) return null;
    if (r.admin_email !== null) {
      return cfg.adminEmails.has(String(r.admin_email).toLowerCase()) ? { owner: ADMIN, admin: true } : null;
    }
    return r.revoked_at === null ? { owner: r.key_id, admin: false } : null;
  }
  if (secret.startsWith(PLATFORM_KEY_PREFIX)) {
    const { rows } = await platform.query('SELECT id FROM api_keys WHERE key_hash = $1 AND revoked_at IS NULL', [sha256Hex(secret)]);
    return rows.length ? { owner: rows[0].id, admin: false } : null;
  }
  return null;
}

export async function authenticate(cfg: Config, platform: Pool, credential: string | null): Promise<Principal> {
  if (!credential) {
    throw new ApiError('authentication_error', 'missing credential: send a platform key as x-api-key or Authorization: Bearer');
  }
  if (credential.startsWith(TOKEN_PREFIX)) {
    const c = verifyToken(cfg, credential);
    // A revoked key kills the tokens it minted.
    if (c.by !== ADMIN && !(await liveKey(platform, c.by))) {
      throw new ApiError('authentication_error', 'the key that issued this token was revoked');
    }
    return { owner: c.own, admin: false, by: c.by, scope: { storeId: c.store, access: c.acc, expiresAt: new Date(c.exp * 1000) } };
  }
  const who = await resolvePlatform(cfg, platform, credential);
  if (!who) throw new ApiError('authentication_error', 'invalid platform key');
  return { ...who, by: who.owner, scope: null };
}

/** Enforces a scoped token's limits for a request on one store. */
export function requireStoreAccess(p: Principal, storeId: string, write: boolean) {
  if (!p.scope) return;
  if (p.scope.storeId !== storeId) throw new ApiError('permission_error', 'this token is scoped to another memory store');
  if (write && p.scope.access !== 'read_write') throw new ApiError('permission_error', 'this token is read-only');
}

/** Listing, creating, archiving and deleting stores, and minting tokens, need a platform credential. */
export function requireFullKey(p: Principal) {
  if (p.scope) throw new ApiError('permission_error', 'this operation needs a platform key, not a scoped token');
}

/** The api_actor recorded on versions: the platform key id, or 'admin'. */
export const actorOf = (p: Principal) => ({ type: 'api_actor', api_key_id: p.by });
