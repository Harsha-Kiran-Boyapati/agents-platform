export type Ev = {
  id: string; type: string; processed_at: string | null; preview?: string;
  [k: string]: unknown;
};
export type Agent = {
  id: string; name: string; version: number; model: { id: string };
  system: string | null; tools: unknown[]; created_at: string; updated_at: string;
};
export type Session = {
  id: string; title: string | null; status: 'idle' | 'running' | 'terminated';
  agent_name?: string; agent_snapshot: Agent; sandbox_id: string | null;
  usage: { input_tokens?: number; output_tokens?: number };
  archived_at: string | null; created_at: string; updated_at: string;
};
export type Block =
  | { kind: 'block'; speaker: 'user' | 'agent'; at: string;
      items: { type: string; id: string; preview: string }[] }
  | { kind: 'gap'; seconds: number }
  | { kind: 'error'; at: string; preview: string }
  | { kind: 'terminated'; at: string }
  | { kind: 'queued'; type: string; preview: string };

async function req<T>(path: string, body?: unknown, method?: string): Promise<T> {
  const r = await fetch('/v1' + path, body === undefined && !method ? undefined : {
    method: method ?? 'POST',
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 200)}`);
  return r.json() as Promise<T>;
}
const data = <T,>(p: Promise<{ data: T }>) => p.then(x => x.data);

export const api = {
  agents: () => data<Agent[]>(req('/agents')),
  agent: (id: string) => req<Agent>(`/agents/${id}`),
  createAgent: (b: { name: string; system?: string | null; model?: string }) =>
    req<Agent>('/agents', b),
  sessions: (agentId?: string) =>
    data<Session[]>(req(`/sessions${agentId ? `?agent_id=${agentId}` : ''}`)),
  session: (id: string) => req<Session>(`/sessions/${id}`),
  createSession: (b: Record<string, unknown>) => req<Session>('/sessions', b),
  updateSession: (id: string, b: Record<string, unknown>) => req<Session>(`/sessions/${id}`, b),
  events: (id: string, preview = false) =>
    data<Ev[]>(req(`/sessions/${id}/events${preview ? '?preview=1' : ''}`)),
  transcript: (id: string) => data<Block[]>(req(`/sessions/${id}/transcript`)),
  threads: (id: string) =>
    data<{ id: string; agent_name: string; parent_thread_id: string | null; status: string }[]>(
      req(`/sessions/${id}/threads`)),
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

export const ago = (iso?: string | null) => {
  if (!iso) return '—';
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  return s < 45 ? 'just now' : s < 3600 ? `${s / 60 | 0}m ago`
    : s < 86400 ? `${s / 3600 | 0}h ago` : new Date(iso).toLocaleDateString();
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
