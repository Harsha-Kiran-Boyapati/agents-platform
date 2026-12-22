import { badRequest } from './errors.ts';

export const encodeCursor = (v: unknown) => Buffer.from(JSON.stringify(v)).toString('base64url');

export function decodeCursor<T>(page: unknown): T | null {
  if (page === undefined || page === null || page === '') return null;
  try {
    return JSON.parse(Buffer.from(String(page), 'base64url').toString('utf8')) as T;
  } catch {
    throw badRequest('page is not a valid cursor');
  }
}

export function parseLimit(raw: unknown, view: string, def = 20): number {
  if (raw === undefined || raw === '') return def;
  const n = Number(raw);
  if (!Number.isInteger(n) || n < 1 || n > 100) throw badRequest('limit must be an integer from 1 to 100');
  if (view === 'full' && n > 20) throw badRequest('limit can be at most 20 with view=full');
  return n;
}

export function parseView(raw: unknown, def: 'basic' | 'full'): 'basic' | 'full' {
  if (raw === undefined || raw === '') return def;
  if (raw !== 'basic' && raw !== 'full') throw badRequest("view must be 'basic' or 'full'");
  return raw;
}

export function parseTime(raw: unknown, name: string): Date | null {
  if (raw === undefined || raw === '') return null;
  const d = new Date(String(raw));
  if (Number.isNaN(d.getTime())) throw badRequest(`${name} must be an RFC 3339 timestamp`);
  return d;
}
