import Fastify, { type FastifyInstance, type FastifyRequest } from 'fastify';
import { timingSafeEqual } from 'node:crypto';
import type { Config } from './config.ts';
import { tx, type Pool } from './db.ts';
import { ApiError, badRequest, errorBody, newRequestId, notFound } from './errors.ts';
import { authenticate, createApiKey, credentialFrom, mintToken, requireOrgKey, type Access } from './auth.ts';
import { newId } from './ids.ts';
import { validatePath, validatePrefix } from './paths.ts';
import { decodeCursor, encodeCursor, parseLimit, parseTime, parseView } from './cursor.ts';
import { memoryOut, storeOut, versionOut } from './serialize.ts';
import { loadStore, assertWritable } from './stores.ts';
import { createMemory, deleteMemory, parsePrecondition, updateMemory, validateContent } from './memories.ts';

type Q = Record<string, string | undefined>;
type B = Record<string, unknown>;

function validateName(raw: unknown): string {
  if (typeof raw !== 'string' || raw.length < 1 || raw.length > 255) throw badRequest('name must be 1 to 255 characters');
  if (/[\u0000-\u001f\u007f]/.test(raw)) throw badRequest("name can't contain control characters");
  return raw;
}

function bool(raw: unknown): boolean {
  return raw === 'true' || raw === '1';
}

export function buildApp(cfg: Config, pool: Pool): FastifyInstance {
  const app = Fastify({
    logger: process.env.NODE_ENV === 'test' ? false : { level: process.env.LOG_LEVEL ?? 'info' },
    // JSON escaping can grow content up to 6x; the byte cap on content itself is checked after parsing.
    bodyLimit: cfg.maxMemoryBytes * 6 + 64 * 1024,
    genReqId: () => newRequestId(),
  });

  app.addHook('onRequest', async (req, reply) => {
    reply.header('request-id', req.id);
  });

  app.setErrorHandler((err: any, req, reply) => {
    let e: ApiError;
    if (err instanceof ApiError) e = err;
    else if (err.code === 'FST_ERR_CTP_BODY_TOO_LARGE') e = new ApiError('request_too_large', 'request body is too large');
    else if (err.statusCode && err.statusCode < 500) e = badRequest(err.message);
    else {
      req.log.error({ err }, 'unhandled error');
      e = new ApiError('api_error', 'internal server error');
    }
    reply.status(e.status).send(errorBody(e, req.id));
  });

  app.setNotFoundHandler((req, reply) => {
    const e = notFound(`route ${req.method} ${req.url.split('?')[0]}`);
    reply.status(404).send(errorBody(e, req.id));
  });

  app.get('/health', async () => {
    await pool.query('SELECT 1');
    return { ok: true };
  });

  const auth = async (req: FastifyRequest) => {
    req.principal = await authenticate(pool, cfg.tokenSecret, credentialFrom(req));
  };

  // ---------------------------------------------------------------- memory stores
  app.register(async (v1) => {
    v1.addHook('preHandler', auth);

    v1.post('/v1/memory_stores', async (req) => {
      const p = req.principal!;
      requireOrgKey(p);
      const body = (req.body ?? {}) as B;
      const name = validateName(body.name);
      const { rows } = await pool.query(
        'INSERT INTO memory_stores (id, org_id, name) VALUES ($1,$2,$3) RETURNING *',
        [newId('memstore'), p.orgId, name],
      );
      return storeOut(rows[0]);
    });

    v1.get('/v1/memory_stores', async (req) => {
      const p = req.principal!;
      requireOrgKey(p);
      const q = req.query as Q;
      const limit = parseLimit(q.limit, 'basic');
      const cur = decodeCursor<{ t: string; id: string }>(q.page);
      const gte = parseTime(q['created_at[gte]'], 'created_at[gte]');
      const lte = parseTime(q['created_at[lte]'], 'created_at[lte]');
      const { rows } = await pool.query(
        `SELECT * FROM memory_stores WHERE org_id = $1
           AND ($2::boolean OR archived_at IS NULL)
           AND ($3::timestamptz IS NULL OR created_at >= $3)
           AND ($4::timestamptz IS NULL OR created_at <= $4)
           AND ($5::timestamptz IS NULL OR (created_at, id) < ($5, $6))
         ORDER BY created_at DESC, id DESC LIMIT $7`,
        [p.orgId, bool(q.include_archived), gte, lte, cur?.t ?? null, cur?.id ?? null, limit + 1],
      );
      const more = rows.length > limit;
      const page = rows.slice(0, limit);
      const last = page[page.length - 1];
      return {
        data: page.map(storeOut),
        next_page: more ? encodeCursor({ t: new Date(last.created_at).toISOString(), id: last.id }) : null,
      };
    });

    v1.get('/v1/memory_stores/:store', async (req) => {
      const { store } = req.params as { store: string };
      const c = await pool.connect();
      try {
        return storeOut(await loadStore(c, req.principal!, store, { write: false }));
      } finally {
        c.release();
      }
    });

    v1.post('/v1/memory_stores/:store', async (req) => {
      const p = req.principal!;
      requireOrgKey(p);
      const { store } = req.params as { store: string };
      const body = (req.body ?? {}) as B;
      return tx(pool, async (c) => {
        const s = await loadStore(c, p, store, { write: true, lock: true });
        assertWritable(s);
        if (body.name === undefined || body.name === null) return storeOut(s);
        const { rows } = await c.query(
          'UPDATE memory_stores SET name = $2, updated_at = now() WHERE id = $1 RETURNING *',
          [store, validateName(body.name)],
        );
        return storeOut(rows[0]);
      });
    });

    v1.post('/v1/memory_stores/:store/archive', async (req) => {
      const p = req.principal!;
      requireOrgKey(p);
      const { store } = req.params as { store: string };
      return tx(pool, async (c) => {
        const s = await loadStore(c, p, store, { write: true, lock: true });
        if (s.archived_at) return storeOut(s);
        const { rows } = await c.query(
          'UPDATE memory_stores SET archived_at = now(), updated_at = now() WHERE id = $1 RETURNING *',
          [store],
        );
        return storeOut(rows[0]);
      });
    });

    v1.delete('/v1/memory_stores/:store', async (req) => {
      const p = req.principal!;
      requireOrgKey(p);
      const { store } = req.params as { store: string };
      const { rowCount } = await pool.query('DELETE FROM memory_stores WHERE id = $1 AND org_id = $2', [store, p.orgId]);
      if (!rowCount) throw notFound('memory store');
      return { type: 'memory_store_deleted', id: store };
    });

    // Extension: mint a short-lived token that reaches only this store.
    v1.post('/v1/memory_stores/:store/tokens', async (req) => {
      const p = req.principal!;
      requireOrgKey(p);
      const { store } = req.params as { store: string };
      const body = (req.body ?? {}) as B;
      const access = (body.access ?? 'read_write') as Access;
      if (access !== 'read_only' && access !== 'read_write') throw badRequest("access must be 'read_only' or 'read_write'");
      const ttl = body.expires_in ?? 900;
      if (!Number.isInteger(ttl) || (ttl as number) < 1 || (ttl as number) > cfg.maxTokenTtlSeconds) {
        throw badRequest(`expires_in must be an integer from 1 to ${cfg.maxTokenTtlSeconds} seconds`);
      }
      const c = await pool.connect();
      try {
        await loadStore(c, p, store, { write: false });
      } finally {
        c.release();
      }
      const exp = Math.floor(Date.now() / 1000) + (ttl as number);
      return {
        type: 'memory_store_token',
        token: mintToken(cfg.tokenSecret, { org: p.orgId, kid: p.apiKeyId, store, acc: access, exp }),
        memory_store_id: store,
        access,
        expires_at: new Date(exp * 1000).toISOString(),
      };
    });

    // ---------------------------------------------------------------- memories
    v1.post('/v1/memory_stores/:store/memories', async (req) => {
      const { store } = req.params as { store: string };
      const q = req.query as Q;
      const view = parseView(q.view, 'basic');
      const body = (req.body ?? {}) as B;
      const path = validatePath(body.path);
      const content = validateContent(cfg, body.content);
      const mem = await tx(pool, (c) => createMemory(c, cfg, req.principal!, store, path, content));
      return memoryOut(mem, view);
    });

    v1.get('/v1/memory_stores/:store/memories', async (req) => {
      const { store } = req.params as { store: string };
      const q = req.query as Q;
      const view = parseView(q.view, 'basic');
      const limit = parseLimit(q.limit, view);
      const prefix = validatePrefix(q.path_prefix);
      const depth = q.depth === undefined || q.depth === '' ? 0 : Number(q.depth);
      if (depth !== 0 && depth !== 1) throw badRequest('depth must be 0 (whole subtree) or 1 (direct children)');
      const cur = decodeCursor<{ k: string }>(q.page);
      const c = await pool.connect();
      try {
        await loadStore(c, req.principal!, store, { write: false });
        let items: any[];
        let more: boolean;
        let lastKey: string | undefined;
        if (depth === 0) {
          const { rows } = await c.query(
            `SELECT * FROM memories WHERE store_id = $1 AND starts_with(path, $2)
               AND ($3::text IS NULL OR path > $3 COLLATE "C")
             ORDER BY path LIMIT $4`,
            [store, prefix, cur?.k ?? null, limit + 1],
          );
          more = rows.length > limit;
          const page = rows.slice(0, limit);
          lastKey = page[page.length - 1]?.path;
          items = page.map((r) => memoryOut(r, view));
        } else {
          const { rows } = await c.query(
            `WITH m AS (
               SELECT id, path, substr(path, length($2) + 1) AS rest
               FROM memories WHERE store_id = $1 AND starts_with(path, $2)
             ), k AS (
               SELECT (CASE WHEN strpos(rest, '/') > 0 THEN $2 || split_part(rest, '/', 1) || '/' ELSE path END) COLLATE "C" AS key,
                      strpos(rest, '/') > 0 AS is_prefix, id
               FROM m
             )
             SELECT key, is_prefix, min(id) AS id FROM k
             WHERE $3::text IS NULL OR key > $3 COLLATE "C"
             GROUP BY key, is_prefix ORDER BY key LIMIT $4`,
            [store, prefix, cur?.k ?? null, limit + 1],
          );
          more = rows.length > limit;
          const page = rows.slice(0, limit);
          lastKey = page[page.length - 1]?.key;
          const ids = page.filter((r) => !r.is_prefix).map((r) => r.id);
          const byId = new Map<string, any>();
          if (ids.length) {
            for (const r of (await c.query('SELECT * FROM memories WHERE id = ANY($1)', [ids])).rows) byId.set(r.id, r);
          }
          items = page.map((r) => (r.is_prefix ? { type: 'memory_prefix', path: r.key } : memoryOut(byId.get(r.id), view)));
        }
        return { data: items, next_page: more && lastKey ? encodeCursor({ k: lastKey }) : null };
      } finally {
        c.release();
      }
    });

    v1.get('/v1/memory_stores/:store/memories/:memory', async (req) => {
      const { store, memory } = req.params as { store: string; memory: string };
      const q = req.query as Q;
      const view = parseView(q.view, 'full');
      const c = await pool.connect();
      try {
        await loadStore(c, req.principal!, store, { write: false });
        const { rows } = await c.query('SELECT * FROM memories WHERE id = $1 AND store_id = $2', [memory, store]);
        if (!rows.length) throw notFound('memory');
        const mem = rows[0];
        if (q.version === undefined || q.version === '') return memoryOut(mem, view);
        // Extension: read an older version by number, shaped as the memory was then.
        const n = Number(q.version);
        if (!Number.isInteger(n) || n < 1) throw badRequest('version must be a positive integer');
        if (n > mem.version) throw notFound(`version ${n}`);
        const v = (await c.query('SELECT * FROM memory_versions WHERE memory_id = $1 AND version = $2', [memory, n])).rows[0];
        if (!v) throw notFound(`version ${n} (only the newest ${cfg.keepVersions} versions are kept)`);
        return memoryOut({
          ...mem, path: v.path, content: v.content, content_sha256: v.content_sha256,
          content_size_bytes: v.content_size_bytes, version: v.version, head_version_id: v.id, updated_at: v.created_at,
        }, view);
      } finally {
        c.release();
      }
    });

    const update = async (req: FastifyRequest) => {
      const { store, memory } = req.params as { store: string; memory: string };
      const q = req.query as Q;
      const view = parseView(q.view, 'basic');
      const body = (req.body ?? {}) as B;
      const path = body.path === undefined || body.path === null ? undefined : validatePath(body.path);
      const content = body.content === undefined || body.content === null ? undefined : validateContent(cfg, body.content);
      const precondition = parsePrecondition(body.precondition);
      const mem = await tx(pool, (c) => updateMemory(c, cfg, req.principal!, store, memory, { path, content, precondition }));
      return memoryOut(mem, view);
    };
    v1.post('/v1/memory_stores/:store/memories/:memory', update); // what Anthropic's SDK sends
    v1.patch('/v1/memory_stores/:store/memories/:memory', update);

    v1.delete('/v1/memory_stores/:store/memories/:memory', async (req) => {
      const { store, memory } = req.params as { store: string; memory: string };
      const q = req.query as Q;
      let pre = null;
      if (q.expected_content_sha256) pre = parsePrecondition({ type: 'content_sha256', content_sha256: q.expected_content_sha256 });
      if (q.expected_version) pre = parsePrecondition({ type: 'version', version: Number(q.expected_version) });
      await tx(pool, (c) => deleteMemory(c, cfg, req.principal!, store, memory, pre));
      return { type: 'memory_deleted', id: memory };
    });

    // ---------------------------------------------------------------- memory versions
    v1.get('/v1/memory_stores/:store/memory_versions', async (req) => {
      const { store } = req.params as { store: string };
      const q = req.query as Q;
      const view = parseView(q.view, 'basic');
      const limit = parseLimit(q.limit, view);
      const order = q.order ?? 'desc'; // extension: 'asc' + sequence[gt] gives a changes feed
      if (order !== 'asc' && order !== 'desc') throw badRequest("order must be 'asc' or 'desc'");
      const cur = decodeCursor<{ s: number; o: string }>(q.page);
      if (cur && cur.o !== order) throw badRequest('this page cursor was made with a different order');
      if (q.operation && !['created', 'modified', 'deleted'].includes(q.operation)) {
        throw badRequest("operation must be 'created', 'modified' or 'deleted'");
      }
      const gt = q['sequence[gt]'];
      if (gt !== undefined && !/^\d+$/.test(gt)) throw badRequest('sequence[gt] must be a non-negative integer');
      const cmp = order === 'asc' ? '>' : '<';
      const c = await pool.connect();
      try {
        await loadStore(c, req.principal!, store, { write: false });
        const { rows } = await c.query(
          `SELECT * FROM memory_versions WHERE store_id = $1
             AND ($2::text IS NULL OR memory_id = $2)
             AND ($3::text IS NULL OR operation = $3)
             AND ($4::text IS NULL OR api_key_id = $4)
             AND ($5::text IS NULL OR created_by->>'session_id' = $5)
             AND ($6::text IS NULL OR created_by->>'service_account_id' = $6)
             AND ($7::timestamptz IS NULL OR created_at >= $7)
             AND ($8::timestamptz IS NULL OR created_at <= $8)
             AND ($9::bigint IS NULL OR sequence > $9)
             AND ($10::bigint IS NULL OR sequence ${cmp} $10)
           ORDER BY sequence ${order} LIMIT $11`,
          [store, q.memory_id ?? null, q.operation ?? null, q.api_key_id ?? null, q.session_id ?? null,
            q.service_account_id ?? null, parseTime(q['created_at[gte]'], 'created_at[gte]'),
            parseTime(q['created_at[lte]'], 'created_at[lte]'), gt ?? null, cur?.s ?? null, limit + 1],
        );
        const more = rows.length > limit;
        const page = rows.slice(0, limit);
        const last = page[page.length - 1];
        return {
          data: page.map((r) => versionOut(r, view)),
          next_page: more ? encodeCursor({ s: last.sequence, o: order }) : null,
        };
      } finally {
        c.release();
      }
    });

    v1.get('/v1/memory_stores/:store/memory_versions/:version', async (req) => {
      const { store, version } = req.params as { store: string; version: string };
      const view = parseView((req.query as Q).view, 'full');
      const c = await pool.connect();
      try {
        await loadStore(c, req.principal!, store, { write: false });
        const { rows } = await c.query('SELECT * FROM memory_versions WHERE id = $1 AND store_id = $2', [version, store]);
        if (!rows.length) throw notFound('memory version');
        return versionOut(rows[0], view);
      } finally {
        c.release();
      }
    });

    v1.post('/v1/memory_stores/:store/memory_versions/:version/redact', async (req) => {
      const { store, version } = req.params as { store: string; version: string };
      const p = req.principal!;
      return tx(pool, async (c) => {
        await loadStore(c, p, store, { write: true, lock: true });
        const { rows } = await c.query('SELECT * FROM memory_versions WHERE id = $1 AND store_id = $2 FOR UPDATE', [version, store]);
        if (!rows.length) throw notFound('memory version');
        const head = await c.query('SELECT 1 FROM memories WHERE head_version_id = $1', [version]);
        if (head.rows.length) {
          throw new ApiError('conflict_error', 'this version is the current head of a live memory; write a new version or delete the memory first');
        }
        if (rows[0].redacted_at) return versionOut(rows[0], 'basic');
        const { rows: out } = await c.query(
          `UPDATE memory_versions SET content = NULL, content_sha256 = NULL, content_size_bytes = NULL, path = NULL,
             redacted_at = now(), redacted_by = $2 WHERE id = $1 RETURNING *`,
          [version, JSON.stringify({ type: 'api_actor', api_key_id: p.apiKeyId })],
        );
        return versionOut(out[0], 'basic');
      });
    });
  });

  // ---------------------------------------------------------------- admin (orgs and API keys)
  app.register(async (admin) => {
    admin.addHook('preHandler', async (req) => {
      const given = Buffer.from(credentialFrom(req) ?? '');
      const want = Buffer.from(cfg.adminToken);
      if (!cfg.adminToken || given.length !== want.length || !timingSafeEqual(given, want)) {
        throw new ApiError('authentication_error', 'invalid admin token');
      }
    });

    const keyOut = (r: any, key?: string) => ({
      type: 'api_key', id: r.id, org_id: r.org_id, name: r.name, key_hint: r.key_hint,
      created_at: new Date(r.created_at).toISOString(), revoked_at: r.revoked_at ? new Date(r.revoked_at).toISOString() : null,
      ...(key ? { key } : {}),
    });

    admin.post('/admin/orgs', async (req) => {
      const name = validateName(((req.body ?? {}) as B).name);
      const { rows } = await pool.query('INSERT INTO orgs (id, name) VALUES ($1,$2) RETURNING *', [newId('org'), name]);
      const { key, record } = await createApiKey(pool, rows[0].id, 'default');
      return {
        org: { type: 'org', id: rows[0].id, name: rows[0].name, created_at: new Date(rows[0].created_at).toISOString() },
        api_key: keyOut(record, key),
      };
    });

    admin.post('/admin/orgs/:org/api_keys', async (req) => {
      const { org } = req.params as { org: string };
      const body = (req.body ?? {}) as B;
      const exists = await pool.query('SELECT 1 FROM orgs WHERE id = $1', [org]);
      if (!exists.rows.length) throw notFound('org');
      const { key, record } = await createApiKey(pool, org, typeof body.name === 'string' ? body.name : '');
      return keyOut(record, key);
    });

    admin.get('/admin/orgs/:org/api_keys', async (req) => {
      const { org } = req.params as { org: string };
      const { rows } = await pool.query('SELECT * FROM api_keys WHERE org_id = $1 ORDER BY created_at', [org]);
      return { data: rows.map((r) => keyOut(r)) };
    });

    admin.post('/admin/api_keys/:key/revoke', async (req) => {
      const { key } = req.params as { key: string };
      const { rows } = await pool.query(
        'UPDATE api_keys SET revoked_at = COALESCE(revoked_at, now()) WHERE id = $1 RETURNING *', [key]);
      if (!rows.length) throw notFound('API key');
      return keyOut(rows[0]);
    });
  });

  return app;
}
