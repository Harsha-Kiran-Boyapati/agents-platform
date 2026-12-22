// The coach's brain on agents-platform (the API in this repo), over its public HTTP API,
// the way apps/builder/create_agent.py talks to it. The platform calls the model through
// OpenRouter with the key it already has, so the coach needs no key of its own: only
// PLATFORM_URL (default http://api:8080 inside compose) and PLATFORM_API_TOKEN.
//
// One platform session per call. The app keeps the person's memory itself (memory.js) and
// hands it to the coach at the start of each call, so nothing about a person lives in the
// platform beyond that call's log.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const SYSTEM = readFileSync(join(here, 'system_prompt.md'), 'utf8');
const NAME = 'Career Coach';

export function platformCoach({ url, token, model, agentId: fixedAgentId, log = console }) {
  const base = url.replace(/\/$/, '');
  const auth = token ? { authorization: `Bearer ${token}` } : {};

  async function api(method, path, body) {
    const r = await fetch(base + path, {
      method,
      headers: { 'content-type': 'application/json', ...auth },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    const text = await r.text();
    if (!r.ok) {
      const err = new Error(`${method} ${path} -> ${r.status} ${text.slice(0, 200)}`);
      err.code = r.status === 429 ? 'slow_down' : 'coach_unavailable';
      throw err;
    }
    return text ? JSON.parse(text) : {};
  }

  // Find the Career Coach agent by its metadata slug, create it if missing, and keep its
  // system prompt and model in step with this app (a changed field mints a new version).
  let agentId = fixedAgentId || null;
  async function ensureAgent() {
    if (agentId) return agentId;
    const definition = {
      name: NAME,
      description: 'A voice-first career coach. Helps people think about their work; it does not decide for them.',
      model,
      system: SYSTEM,
      tools: [],
      metadata: { product: NAME, slug: 'coach', path: '/coach/',
        blurb: 'Talk through your career out loud. Your coach remembers what you said and follows up.' },
    };
    let found = null;
    for (let page = null, n = 0; n < 20; n++) {
      const q = new URLSearchParams({ limit: '100', ...(page ? { after: page } : {}) });
      const out = await api('GET', `/v1/agents?${q}`);
      found = (out.data || []).find((a) => a.metadata?.slug === 'coach' && !a.archived_at);
      if (found || !out.next_page) break;
      page = out.next_page;
    }
    if (!found) {
      found = await api('POST', '/v1/agents', definition);
      log.log(`created agent ${found.id} (${NAME})`);
    } else if (found.system !== SYSTEM || (found.model?.id || found.model) !== model) {
      found = await api('POST', `/v1/agents/${found.id}`, { ...definition, version: found.version });
      log.log(`updated agent ${found.id} to version ${found.version}`);
    }
    agentId = found.id;
    return agentId;
  }

  // Read the session's event stream (SSE) from `after`, until the coach goes idle after
  // the given user message. The platform's stream hangs up once a session settles, so a
  // dropped connection just reconnects from the last event seen.
  async function untilIdle(call, userEventId, onText) {
    const deadline = Date.now() + 120_000;
    let sawUser = !userEventId;
    let reply = '';
    while (Date.now() < deadline) {
      const q = call.cursor ? `?after=${encodeURIComponent(call.cursor)}` : '';
      const r = await fetch(`${base}/v1/sessions/${call.id}/events/stream${q}`, { headers: { accept: 'text/event-stream', ...auth } });
      if (!r.ok || !r.body) throw Object.assign(new Error(`stream ${r.status}`), { code: 'coach_unavailable' });
      const reader = r.body.getReader();
      const dec = new TextDecoder();
      let buf = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true }).replace(/\r\n/g, '\n');
        let i;
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const frame = buf.slice(0, i); buf = buf.slice(i + 2);
          const data = frame.split('\n').filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trimStart()).join('\n');
          if (!data) continue;
          let e; try { e = JSON.parse(data); } catch { continue; }
          if (e.processed_at) call.cursor = e.processed_at;
          if (e.id === userEventId) sawUser = true;
          if (!sawUser) continue;
          if (e.type === 'agent.message') {
            const text = (e.content || []).filter((c) => c.type === 'text').map((c) => c.text).join('');
            if (text) { reply += (reply ? ' ' : '') + text; onText?.(text); }
          } else if (e.type === 'session.error') {
            throw Object.assign(new Error(e.error?.message || 'session error'), { code: 'coach_unavailable' });
          } else if (e.type === 'session.status_idle' || e.type === 'session.status_terminated') {
            try { await reader.cancel(); } catch {}
            return reply;
          }
        }
      }
      await new Promise((res) => setTimeout(res, 300));
    }
    throw Object.assign(new Error('the coach took too long'), { code: 'coach_unavailable' });
  }

  const userMessage = (text) => ({ type: 'user.message', content: [{ type: 'text', text }] });

  async function send(call, text, onText) {
    const out = await api('POST', `/v1/sessions/${call.id}/events`, { events: [userMessage(text)] });
    const id = out.data?.[0]?.id;
    return untilIdle(call, id, onText);
  }

  return {
    ensureAgent,
    // Open a call. With `context` (the person's memory), the coach reads it and greets them.
    async open(uid, name, context) {
      const agent = await ensureAgent();
      const s = await api('POST', '/v1/sessions', { agent, title: `coach ${name || uid.slice(0, 8)}` });
      const call = { id: s.id, cursor: null };
      let greeting = '';
      if (context) greeting = await send(call, context);
      return { session: call, greeting };
    },
    // The SDK-style async iterator the server expects: yields { delta } as the coach speaks.
    async *stream(call, text) {
      const queue = []; let wake; let finished = false; let failure = null;
      send(call, text, (t) => { queue.push(t); wake?.(); })
        .then(() => { finished = true; wake?.(); }, (err) => { failure = err; finished = true; wake?.(); });
      for (;;) {
        if (queue.length) { yield { delta: queue.shift() + ' ' }; continue; }
        if (finished) { if (failure) throw failure; return; }
        await new Promise((res) => { wake = res; });
        wake = null;
      }
    },
    run: (call, text) => send(call, text),
    async close(call) {
      try { await api('POST', `/v1/sessions/${call.id}/archive`, {}); } catch { /* still running: fine */ }
    },
  };
}
