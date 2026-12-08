import { authHeaders } from './auth';

export type Ev = {
  id: string; type: string; processed_at: string | null; preview?: string;
  [k: string]: unknown;
};
export type Agent = {
  owner?: string; visibility?: 'public' | 'private';
  id: string; name: string; version: number; model: { id: string };
  system: string | null; tools: unknown[]; created_at: string; updated_at: string;
  sandbox?: { lifecycle?: 'turn' | 'session'; port?: number; start?: string };
  // the backend grew these; the list shows status, the rest are read where useful
  archived_at?: string | null; description?: string | null; current_version?: number;
  /** `product`, `blurb`: an agent with these gets a card on the home screen */
  metadata?: Record<string, string>;
};
export type Session = {
  owner?: string;
  id: string; title: string | null; status: 'idle' | 'running' | 'terminated';
  agent_name?: string; agent_snapshot: Agent;
  usage: { input_tokens?: number; output_tokens?: number };
  archived_at: string | null; created_at: string; updated_at: string;
};
export type Block =
  | { kind: 'block'; speaker: 'user' | 'agent'; at: string;
      items: { type: string; id: string; preview: string }[] }
  | { kind: 'gap'; seconds: number }
  | { kind: 'error'; at: string; preview: string }
  | { kind: 'terminated'; at: string }
  | { kind: 'interrupted'; at: string }
  | { kind: 'queued'; type: string; preview: string };

export class Unauthorized extends Error {}

async function req<T>(path: string, body?: unknown, method?: string): Promise<T> {
  const r = await fetch('/v1' + path, {
    method: method ?? (body === undefined ? 'GET' : 'POST'),
    headers: {
      ...authHeaders(),
      ...(body === undefined ? {} : { 'content-type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  // A distinct type, because every screen needs to react to this the same way --
  // ask for a token -- and none of them should have to parse a message to know.
  if (r.status === 401) throw new Unauthorized('a token is required');
  if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 200)}`);
  return r.json() as Promise<T>;
}
type Page<T> = { data: T[]; has_more: boolean; next_page: string | null };

/**
 * Every list endpoint is paged (agents 20, sessions 50, events 100 by default,
 * MAX_LIMIT 200). This UI searches, filters and sorts across the whole set, so
 * page one is not "most of it" -- it is a wrong answer rendered confidently.
 * Follow the cursor instead.
 *
 * `cap` is a stop, not a page size: without it one pathological log is an
 * unbounded fetch loop. Hitting it sets `capped`, and the screen says so
 * rather than quietly showing a prefix.
 */
async function all<T>(path: string, cap = 25): Promise<T[] & { capped?: boolean }> {
  const rows: T[] = [];
  const join = path.includes('?') ? '&' : '?';
  let url = `${path}${join}limit=200`;
  for (let i = 0; i < cap; i++) {
    const page = await req<Page<T>>(url);
    rows.push(...page.data);
    if (!page.has_more || !page.next_page) return rows;
    url = `${path}${join}limit=200&after=${encodeURIComponent(page.next_page)}`;
  }
  return Object.assign(rows, { capped: true });
}

/** One invited person, as the admin sees them. */
export type Person = {
  id: string; label: string; email: string | null; spend_cap_cents: number;
  spent_cents: number; created_at: string; revoked_at: string | null;
};

/** A product card's worth of an agent. Public: the home screen shows it before sign-in. */
/** One saved version of a session's files. */
export type Checkpoint = { id: string; seq: number; label: string | null; size: number;
                           created_at: string }

export type Product = { id: string; product: string; slug: string | null;
                        path: string | null; blurb: string | null }

export const api = {
  products: (): Promise<Product[]> =>
    fetch('/auth/products').then(r => r.json()).then(b => b.data ?? []).catch(() => []),
  /** Whether the caller is the admin: which screens to draw, not what they may do. */
  me: () => req<{ admin: boolean; id: string }>('/me'),
  people: () => req<{ data: Person[] }>('/keys').then(x => x.data),
  invite: (b: { email: string; spend_cap_cents?: number }) => req<Person>('/keys', b),
  setCap: (id: string, spend_cap_cents: number) => req<Person>(`/keys/${id}`, { spend_cap_cents }),
  revokePerson: (id: string) => req<Person>(`/keys/${id}/revoke`, {}),
  agents: () => all<Agent>('/agents'),
  agent: (id: string) => req<Agent>(`/agents/${id}`),
  createAgent: (b: { name: string; system?: string | null; model?: string }) =>
    req<Agent>('/agents', b),
  sessions: (agentId?: string) =>
    all<Session>(`/sessions${agentId ? `?agent_id=${agentId}` : ''}`),
  session: (id: string) => req<Session>(`/sessions/${id}`),
  createSession: (b: Record<string, unknown>) => req<Session>('/sessions', b),
  checkpoints: (id: string) =>
    req<{ data: Checkpoint[] }>(`/sessions/${id}/checkpoints`).then(b => b.data),
  /** The session's saved files as a gzipped tar: the newest, whatever version that is. */
  workspace: async (id: string): Promise<ArrayBuffer | null> => {
    const r = await fetch(`/v1/sessions/${id}/workspace`, { headers: authHeaders(), cache: 'no-cache' });
    if (r.status === 404) return null;
    if (!r.ok) throw new Error(`${r.status}`);
    return r.arrayBuffer();
  },
  restoreCheckpoint: (id: string, seq: number) =>
    req<{ restored: number }>(`/sessions/${id}/checkpoints/${seq}/restore`, {}),
  updateAgent: (id: string, b: Record<string, unknown>) => req<Agent>(`/agents/${id}`, b),
  updateSession: (id: string, b: Record<string, unknown>) => req<Session>(`/sessions/${id}`, b),
  events: (id: string, preview = false) =>
    all<Ev>(`/sessions/${id}/events${preview ? '?preview=1' : ''}`),
  transcript: (id: string) => req<{ data: Block[] }>(`/sessions/${id}/transcript`)
    .then(x => x.data),
  threads: (id: string) =>
    req<{ data: { id: string; agent_name: string; parent_thread_id: string | null
                  status: string }[] }>(`/sessions/${id}/threads`).then(x => x.data),
  /** Where a `session`-lifecycle agent's dev server answers (ADR-0015). 404
   *  for agents that serve nothing; `url` is null until the first box starts. */
  preview: (id: string) =>
    req<{ url: string | null; port: number; reason?: string }>(`/sessions/${id}/preview`),
  archive: (id: string) => req<Session>(`/sessions/${id}/archive`, {}),
  remove: (id: string) => req<{ deleted: boolean }>(`/sessions/${id}`, undefined, 'DELETE'),
  /** The worker stops applying input when it reaches this, so it is just an
   *  event -- there is no separate interrupt verb, exactly as upstream. */
  interrupt: (id: string) =>
    req(`/sessions/${id}/events`, { events: [{ type: 'user.interrupt' }] }),
  send: (id: string, text: string) =>
    req(`/sessions/${id}/events`,
      { events: [{ type: 'user.message', content: [{ type: 'text', text }] }] }),
};

/** Spelled out, as the console spells it: at these widths "12h" saves one
 *  character and costs a beat of decoding. */
export const ago = (iso?: string | null) => {
  if (!iso) return '—';
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  const n = (v: number, unit: string) =>
    `${v} ${unit}${v === 1 ? '' : 's'} ago`;
  if (s < 45) return 'just now';
  if (s < 3600) return n(Math.floor(s / 60), 'minute');
  if (s < 86400) return n(Math.floor(s / 3600), 'hour');
  if (s < 86400 * 7) return n(Math.floor(s / 86400), 'day');
  return new Date(iso).toLocaleDateString();
};
export const clock = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleTimeString([], { hour12: false }) : '';
export const num = (n = 0) => n >= 1000 ? (n / 1000).toFixed(n >= 10000 ? 0 : 1) + 'k' : String(n);
export const short = (id: string) => id.length > 14 ? `${id.slice(0, 9)}…${id.slice(-4)}` : id;
/** Wall-clock between two stamps, in the console's compact shape (9.1s, 4m, 2h). */
export const dur = (a?: string | null, b?: string | null) => {
  if (!a || !b) return '—';
  const s = Math.max(0, (new Date(b).getTime() - new Date(a).getTime()) / 1000);
  return s < 60 ? `${s.toFixed(1)}s` : s < 3600 ? `${s / 60 | 0}m ${s % 60 | 0}s`
    : `${s / 3600 | 0}h ${(s % 3600) / 60 | 0}m`;
};
export const stamp = (iso?: string | null) => iso
  ? new Date(iso).toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric',
      hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '—';
export const initials = (s: string) => (s || '?').replace(/[^a-z0-9]/gi, ' ').trim()
  .split(/\s+/).slice(0, 2).map(w => w[0]).join('').toUpperCase();
