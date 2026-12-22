import { badRequest } from './errors.ts';

// Anthropic's path rules (leading '/', 1-20 segments, <= 1024 bytes, no empty/'.'/'..' segments),
// narrowed to a strict charset: lowercase letters, digits, '_', '.', '-'.
const SEGMENT = /^[a-z0-9_.-]+$/;

export function validatePath(path: unknown, field = 'path'): string {
  if (typeof path !== 'string') throw badRequest(`${field} must be a string`);
  if (Buffer.byteLength(path, 'utf8') > 1024) throw badRequest(`${field} must be at most 1024 bytes`);
  if (!path.startsWith('/')) throw badRequest(`${field} must start with '/'`);
  const segs = path.slice(1).split('/');
  if (segs.length < 1 || segs.length > 20) throw badRequest(`${field} must have 1 to 20 segments`);
  for (const s of segs) {
    if (s === '') throw badRequest(`${field} can't have empty segments or a trailing '/'`);
    if (s === '.' || s === '..') throw badRequest(`${field} segments can't be '.' or '..'`);
    if (!SEGMENT.test(s)) {
      throw badRequest(`${field} may only contain lowercase letters, digits, '_', '.', '-' and '/'`);
    }
  }
  return path;
}

/** A list prefix: '/' or a valid path followed by '/'. */
export function validatePrefix(prefix: unknown): string {
  if (prefix === undefined || prefix === '') return '/';
  if (typeof prefix !== 'string' || !prefix.endsWith('/')) throw badRequest("path_prefix must end with '/'");
  if (prefix === '/') return prefix;
  validatePath(prefix.slice(0, -1), 'path_prefix');
  return prefix;
}
