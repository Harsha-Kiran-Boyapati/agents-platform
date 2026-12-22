import type { Client } from './db.ts';
import type { Principal } from './auth.ts';
import type { Config } from './config.ts';
import { ApiError, badRequest, notFound } from './errors.ts';
import { newId, sha256Hex } from './ids.ts';
import { loadStore, assertWritable } from './stores.ts';

export type Precondition = { type: 'content_sha256'; content_sha256: string } | { type: 'version'; version: number };

const SHA = /^[a-f0-9]{64}$/;

export function parsePrecondition(raw: unknown): Precondition | null {
  if (raw === undefined || raw === null) return null;
  if (typeof raw !== 'object') throw badRequest('precondition must be an object');
  const p = raw as Record<string, unknown>;
  if (p.type === 'content_sha256') {
    if (typeof p.content_sha256 !== 'string' || !SHA.test(p.content_sha256)) {
      throw badRequest('precondition.content_sha256 must be 64 lowercase hex characters');
    }
    return { type: 'content_sha256', content_sha256: p.content_sha256 };
  }
  if (p.type === 'version') {
    if (!Number.isInteger(p.version) || (p.version as number) < 1) {
      throw badRequest('precondition.version must be a positive integer');
    }
    return { type: 'version', version: p.version as number };
  }
  throw badRequest("precondition.type must be 'content_sha256' or 'version'");
}

function checkPrecondition(mem: any, pre: Precondition | null) {
  if (!pre) return;
  const ok = pre.type === 'content_sha256' ? mem.content_sha256 === pre.content_sha256 : mem.version === pre.version;
  if (!ok) {
    throw new ApiError('memory_precondition_failed_error', 'the memory changed since you read it; re-read and retry', {
      current_version: mem.version,
      current_content_sha256: mem.content_sha256,
    });
  }
}

export function validateContent(cfg: Config, raw: unknown): string {
  if (raw === undefined || raw === null) return '';
  if (typeof raw !== 'string') throw badRequest('content must be a string');
  if (raw.includes('\u0000')) throw badRequest('content cannot contain NUL characters');
  const size = Buffer.byteLength(raw, 'utf8');
  if (size > cfg.maxMemoryBytes) {
    throw badRequest(`content is ${size} bytes; the maximum is ${cfg.maxMemoryBytes} bytes`);
  }
  return raw;
}

const actor = (p: Principal) => ({ type: 'api_actor', api_key_id: p.apiKeyId });

async function nextSequence(c: Client, storeId: string, memoryDelta: number): Promise<number> {
  const { rows } = await c.query(
    `UPDATE memory_stores SET last_sequence = last_sequence + 1, memory_count = memory_count + $2
     WHERE id = $1 RETURNING last_sequence`,
    [storeId, memoryDelta],
  );
  return rows[0].last_sequence;
}

async function insertVersion(c: Client, p: Principal, v: {
  storeId: string; memoryId: string; version: number; sequence: number; operation: string;
  path: string; content: string | null; sha: string | null; size: number | null;
}) {
  const id = newId('memver');
  const { rows } = await c.query(
    `INSERT INTO memory_versions
       (id, store_id, memory_id, version, sequence, operation, path, content, content_sha256, content_size_bytes, created_by, api_key_id)
     VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) RETURNING *`,
    [id, v.storeId, v.memoryId, v.version, v.sequence, v.operation, v.path, v.content, v.sha, v.size,
      JSON.stringify(actor(p)), p.apiKeyId],
  );
  return rows[0];
}

/** Keeps only the newest `keep` versions of a memory. The head is always the newest. */
async function prune(c: Client, memoryId: string, newest: number, keep: number) {
  await c.query('DELETE FROM memory_versions WHERE memory_id = $1 AND version <= $2', [memoryId, newest - keep]);
}

async function pathTaken(c: Client, storeId: string, path: string, exceptId?: string) {
  const { rows } = await c.query('SELECT id FROM memories WHERE store_id = $1 AND path = $2', [storeId, path]);
  if (rows.length && rows[0].id !== exceptId) {
    throw new ApiError('memory_path_conflict_error', `a memory already exists at ${path}`, {
      conflicting_memory_id: rows[0].id,
      conflicting_path: path,
    });
  }
}

export async function createMemory(c: Client, cfg: Config, p: Principal, storeId: string, path: string, content: string) {
  const store = await loadStore(c, p, storeId, { write: true, lock: true });
  assertWritable(store);
  await pathTaken(c, storeId, path);
  if (store.memory_count >= cfg.maxMemoriesPerStore) {
    throw badRequest(`this memory store holds the maximum of ${cfg.maxMemoriesPerStore} memories`);
  }
  const memoryId = newId('mem');
  const sha = sha256Hex(content);
  const size = Buffer.byteLength(content, 'utf8');
  const sequence = await nextSequence(c, storeId, 1);
  const v = await insertVersion(c, p, { storeId, memoryId, version: 1, sequence, operation: 'created', path, content, sha, size });
  const { rows } = await c.query(
    `INSERT INTO memories (id, store_id, path, content, content_sha256, content_size_bytes, version, head_version_id, created_at, updated_at)
     VALUES ($1,$2,$3,$4,$5,$6,1,$7,$8,$8) RETURNING *`,
    [memoryId, storeId, path, content, sha, size, v.id, v.created_at],
  );
  return rows[0];
}

async function lockMemory(c: Client, storeId: string, memoryId: string) {
  const { rows } = await c.query('SELECT * FROM memories WHERE id = $1 AND store_id = $2 FOR UPDATE', [memoryId, storeId]);
  if (!rows.length) throw notFound('memory');
  return rows[0];
}

export async function updateMemory(
  c: Client, cfg: Config, p: Principal, storeId: string, memoryId: string,
  change: { path?: string; content?: string; precondition: Precondition | null },
) {
  const store = await loadStore(c, p, storeId, { write: true, lock: true });
  assertWritable(store);
  const mem = await lockMemory(c, storeId, memoryId);
  checkPrecondition(mem, change.precondition);
  const path = change.path ?? mem.path;
  const content = change.content ?? mem.content;
  if (path === mem.path && content === mem.content) return mem; // nothing changed: no new version
  if (path !== mem.path) await pathTaken(c, storeId, path, memoryId);
  const sha = sha256Hex(content);
  const size = Buffer.byteLength(content, 'utf8');
  const version = mem.version + 1;
  const sequence = await nextSequence(c, storeId, 0);
  const v = await insertVersion(c, p, { storeId, memoryId, version, sequence, operation: 'modified', path, content, sha, size });
  const { rows } = await c.query(
    `UPDATE memories SET path=$2, content=$3, content_sha256=$4, content_size_bytes=$5, version=$6,
       head_version_id=$7, updated_at=$8 WHERE id=$1 RETURNING *`,
    [memoryId, path, content, sha, size, version, v.id, v.created_at],
  );
  await prune(c, memoryId, version, cfg.keepVersions);
  return rows[0];
}

export async function deleteMemory(c: Client, cfg: Config, p: Principal, storeId: string, memoryId: string, pre: Precondition | null) {
  // Like Anthropic's, an archived store still allows deletes through the API.
  await loadStore(c, p, storeId, { write: true, lock: true });
  const mem = await lockMemory(c, storeId, memoryId);
  checkPrecondition(mem, pre);
  const version = mem.version + 1;
  const sequence = await nextSequence(c, storeId, -1);
  await insertVersion(c, p, { storeId, memoryId, version, sequence, operation: 'deleted', path: mem.path, content: null, sha: null, size: null });
  await c.query('DELETE FROM memories WHERE id = $1', [memoryId]);
  await prune(c, memoryId, version, cfg.keepVersions);
}
