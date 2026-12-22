/**
 * The memory store (services/memstore), mounted at /memstore on the same origin.
 * Same credential as the console: the pasted token as a Bearer header, or the Google
 * login's cookie, which the browser sends by itself. Its errors are Anthropic-shaped
 * ({type: "error", error: {type, message}}), so the message is pulled out for the UI.
 */
import { authHeaders } from './auth'
import { Unauthorized } from './api'

export type Store = {
  id: string; name: string; owner: string; memory_count: number; last_sequence: number
  created_at: string; updated_at: string; archived_at: string | null
}
export type Memory = {
  type: 'memory'; id: string; path: string; content: string | null; version: number
  content_sha256: string; content_size_bytes: number; memory_version_id: string
  created_at: string; updated_at: string
}
export type Prefix = { type: 'memory_prefix'; path: string }
export type Version = {
  id: string; memory_id: string; version: number; sequence: number
  operation: 'created' | 'modified' | 'deleted'; path: string | null; content: string | null
  content_size_bytes: number | null; created_by: { api_key_id?: string } | null
  created_at: string; redacted_at: string | null
}

/** A failed write the screen can explain: who else changed it, or where it collides. */
export class MemError extends Error {
  type: string
  constructor(type: string, message: string) { super(message); this.type = type }
}

async function req<T>(path: string, body?: unknown, method?: string): Promise<T> {
  const r = await fetch('/memstore/v1' + path, {
    method: method ?? (body === undefined ? 'GET' : 'POST'),
    headers: { ...authHeaders(), ...(body === undefined ? {} : { 'content-type': 'application/json' }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (r.status === 401) throw new Unauthorized('a token is required')
  const data = await r.json().catch(() => null)
  if (!r.ok) throw new MemError(data?.error?.type ?? 'error', data?.error?.message ?? `${r.status}`)
  return data as T
}

type Page<T> = { data: T[]; next_page: string | null }

/** Follows next_page, with a stop so one huge store is not an unbounded loop. */
async function all<T>(path: string, cap = 20): Promise<T[]> {
  const rows: T[] = []
  const join = path.includes('?') ? '&' : '?'
  let page: string | null = null
  for (let i = 0; i < cap; i++) {
    const p: Page<T> = await req<Page<T>>(`${path}${join}limit=100${page ? `&page=${encodeURIComponent(page)}` : ''}`)
    rows.push(...p.data)
    if (!p.next_page) break
    page = p.next_page
  }
  return rows
}

const s = (id: string) => `/memory_stores/${encodeURIComponent(id)}`

export const mem = {
  stores: (archived = false) => all<Store>(`/memory_stores${archived ? '?include_archived=true' : ''}`),
  store: (id: string) => req<Store>(s(id)),
  createStore: (name: string) => req<Store>('/memory_stores', { name }),
  archiveStore: (id: string) => req<Store>(`${s(id)}/archive`, {}),
  deleteStore: (id: string) => req<{ id: string }>(s(id), undefined, 'DELETE'),
  /** One level under `prefix`: memories, and folders as memory_prefix rows. */
  list: (id: string, prefix: string) =>
    all<Memory | Prefix>(`${s(id)}/memories?depth=1&path_prefix=${encodeURIComponent(prefix)}`),
  memory: (id: string, mid: string) => req<Memory>(`${s(id)}/memories/${mid}`),
  create: (id: string, path: string, content: string) =>
    req<Memory>(`${s(id)}/memories?view=full`, { path, content }),
  /** Sends the version that was read, so someone else's write in between is a conflict, not a loss. */
  update: (id: string, mid: string, b: { path?: string; content?: string }, version: number) =>
    req<Memory>(`${s(id)}/memories/${mid}?view=full`, { ...b, precondition: { type: 'version', version } }),
  remove: (id: string, mid: string, version: number) =>
    req(`${s(id)}/memories/${mid}?expected_version=${version}`, undefined, 'DELETE'),
  versions: (id: string, mid: string) =>
    all<Version>(`${s(id)}/memory_versions?memory_id=${encodeURIComponent(mid)}`, 3),
  version: (id: string, vid: string) => req<Version>(`${s(id)}/memory_versions/${vid}`),
}

export const bytes = (n?: number | null) =>
  n == null ? '—' : n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`
