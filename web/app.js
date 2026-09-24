'use strict';
const $ = (s, r = document) => r.querySelector(s);
const el = (t, a = {}, ...kids) => {
  const n = document.createElement(t);
  for (const [k, v] of Object.entries(a)) {
    if (k === 'class') n.className = v;
    else if (k === 'html') n.innerHTML = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (v != null) n.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null) n.append(c.nodeType ? c : String(c));
  return n;
};
const api = async (path, opts) => {
  const r = await fetch('/v1' + path, opts && {
    method: opts.method || 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify(opts.body),
  });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
};
const ago = (iso) => {
  if (!iso) return '—';
  const s = (Date.now() - new Date(iso)) / 1000;
  if (s < 60) return `${s | 0}s ago`;
  if (s < 3600) return `${s / 60 | 0}m ago`;
  if (s < 86400) return `${s / 3600 | 0}h ago`;
  return new Date(iso).toLocaleDateString();
};
const clock = (iso) => iso ? new Date(iso).toLocaleTimeString([], { hour12: false }) : '';
const pill = (s) => el('span', { class: `pill ${s}` }, s);

// ---------- agents ----------
async function agentsList(main) {
  const { data } = await api('/agents');
  main.append(
    el('h1', {}, 'Agents'),
    el('p', { class: 'sub' }, 'Create and manage agents. An agent is a versioned definition.'),
    el('div', { class: 'panel' }, el('table', {},
      el('thead', {}, el('tr', {},
        ...['ID', 'Name', 'Model', 'Version', 'Created'].map(h => el('th', {}, h)))),
      el('tbody', {}, data.length ? data.map(a =>
        el('tr', { 'data-href': `#/agents/${a.id}`, onclick: () => location.hash = `#/agents/${a.id}` },
          el('td', { class: 'mono' }, a.id),
          el('td', {}, a.name),
          el('td', { class: 'mono dim' }, a.model.id),
          el('td', {}, String(a.version)),
          el('td', { class: 'dim' }, ago(a.created_at))))
        : el('tr', {}, el('td', { colspan: 5, class: 'empty' }, 'No agents yet.'))))));
}

async function agentDetail(main, id) {
  const a = await api(`/agents/${id}`);
  const sessions = (await api(`/sessions?agent_id=${id}`)).data;
  let raw = false;
  const body = el('div', { class: 'panel' });
  const render = () => {
    body.textContent = '';
    if (raw) { body.append(el('pre', {}, JSON.stringify(a, null, 2))); return; }
    body.append(
      el('div', { class: 'kv' },
        el('div', {}, 'Name'), el('div', {}, a.name),
        el('div', {}, 'Model'), el('div', { class: 'mono' }, a.model.id),
        el('div', {}, 'Version'), el('div', {}, String(a.version)),
        el('div', {}, 'System prompt'),
        el('div', {}, a.system || el('span', { class: 'dim' }, '—')),
        el('div', {}, 'Tools'),
        el('div', { class: 'mono' }, a.tools.length ? a.tools.map(t => t.name || t.type).join(', ') : 'bash (default)')));
  };
  render();
  main.append(
    el('div', { class: 'spread' },
      el('div', {}, el('h1', {}, a.name, ' ', el('span', { class: 'id' }, a.id)),
        el('p', { class: 'sub' }, `version ${a.version} · updated ${ago(a.updated_at)}`)),
      el('div', { class: 'row' },
        el('button', {
          onclick: async () => {
            const s = await api('/sessions', { body: { agent: a.id } });
            location.hash = `#/sessions/${s.id}`;
          }
        }, 'Start session'),
        el('button', { onclick: () => { raw = !raw; render(); } }, 'Rendered / Raw'))),
    body,
    el('div', { class: 'panel' },
      el('h1', { style: 'font-size:14px' }, 'Sessions'),
      sessions.length ? el('table', {}, el('tbody', {}, sessions.map(s =>
        el('tr', { onclick: () => location.hash = `#/sessions/${s.id}` },
          el('td', { class: 'mono' }, s.id), el('td', {}, pill(s.status)),
          el('td', { class: 'dim' }, ago(s.created_at))))))
        : el('div', { class: 'empty' }, 'No sessions from this agent yet.')));
}

// ---------- sessions ----------
async function sessionsList(main) {
  const { data } = await api('/sessions');
  main.append(
    el('h1', {}, 'Sessions'),
    el('p', { class: 'sub' }, 'Trace and steer runs. A session is one workspace and its log.'),
    el('div', { class: 'panel' }, el('table', {},
      el('thead', {}, el('tr', {},
        ...['ID', 'Title', 'Status', 'Agent', 'Tokens in / out', 'Created'].map(h => el('th', {}, h)))),
      el('tbody', {}, data.length ? data.map(s =>
        el('tr', { 'data-href': 1, onclick: () => location.hash = `#/sessions/${s.id}` },
          el('td', { class: 'mono' }, s.id),
          el('td', {}, s.title || el('span', { class: 'dim' }, '—')),
          el('td', {}, pill(s.status)),
          el('td', {}, s.agent_name || ''),
          el('td', { class: 'mono dim' }, `${s.usage.input_tokens || 0} / ${s.usage.output_tokens || 0}`),
          el('td', { class: 'dim' }, ago(s.created_at))))
        : el('tr', {}, el('td', { colspan: 6, class: 'empty' }, 'No sessions yet.'))))));
}

async function sessionDetail(main, id) {
  let s = await api(`/sessions/${id}`);
  const head = el('div'), left = el('div', { class: 'panel' }), right = el('div');
  main.append(head, el('div', { class: 'grid' }, el('div', {}, left, composer()), right));

  function composer() {
    const box = el('input', { type: 'text', placeholder: 'Send a message to the agent' });
    const f = el('form', { class: 'composer', onsubmit: async (e) => {
      e.preventDefault();
      const text = box.value.trim(); if (!text) return;
      box.value = ''; box.disabled = true;
      await api(`/sessions/${id}/events`, { body: { events: [
        { type: 'user.message', content: [{ type: 'text', text }] }] } });
      box.disabled = false; box.focus(); tick();
    } }, box, el('button', { class: 'primary' }, 'Send'));
    if (s.status === 'terminated' || s.archived_at)
      return el('div', { class: 'empty' }, 'Session is archived — no further input.');
    return f;
  }

  function renderHead() {
    head.textContent = '';
    head.append(
      el('div', { class: 'spread' },
        el('div', {}, el('h1', {}, s.title || 'Untitled', ' ', el('span', { class: 'id' }, s.id)),
          el('p', { class: 'sub' }, s.agent_snapshot.name, ' · ', s.agent_snapshot.model.id)),
        el('div', {}, pill(s.status))),
      el('div', { class: 'stat' },
        el('div', {}, el('b', {}, `${s.usage.input_tokens || 0} / ${s.usage.output_tokens || 0}`), 'tokens in / out'),
        el('div', {}, el('b', {}, ago(s.created_at)), 'created'),
        el('div', {}, el('b', {}, ago(s.updated_at)), 'last activity')));
  }

  function renderTranscript(blocks) {
    left.textContent = '';
    if (!blocks.length) { left.append(el('div', { class: 'empty' }, 'Nothing yet.')); return; }
    for (const b of blocks) {
      if (b.kind === 'gap')
        left.append(el('div', { class: 'gap' }, `${Math.round(b.seconds)}s later`));
      else if (b.kind === 'error')
        left.append(el('div', { class: 'errblk' }, el('div', { class: 'who' }, 'Error'), b.preview));
      else if (b.kind === 'terminated')
        left.append(el('div', { class: 'term' }, 'Session terminated'));
      else if (b.kind === 'queued')
        left.append(el('div', { class: 'blk user' },
          el('div', { class: 'who' }, 'User ', pill('queued')),
          el('div', { class: 'item dim' }, b.preview)));
      else
        left.append(el('div', { class: `blk ${b.speaker}` },
          el('div', { class: 'who' }, b.speaker === 'user' ? 'User' : s.agent_snapshot.name,
            ' ', el('span', { class: 'dim' }, clock(b.at))),
          b.items.map(i => el('div', { class: 'item' },
            i.type === 'agent.tool_use' ? el('span', { class: 'mono dim' }, '⚒ ') :
              i.type === 'agent.tool_result' ? el('span', { class: 'mono dim' }, '↳ ') : null,
            el('span', { class: i.type.startsWith('agent.tool') ? 'mono' : '' }, i.preview)))));
    }
  }

  let tab = 'session';
  async function renderInspector() {
    right.textContent = '';
    const tabs = el('div', { class: 'tabs' });
    for (const t of ['session', 'events', 'threads'])
      tabs.append(el('button', { class: t === tab ? 'on' : '', onclick: () => { tab = t; renderInspector(); } }, t));
    const panel = el('div', { class: 'panel' }, tabs);
    right.append(panel);
    if (tab === 'session') {
      panel.append(el('div', { class: 'kv' },
        el('div', {}, 'ID'), el('div', { class: 'mono' }, s.id),
        el('div', {}, 'Status'), el('div', {}, s.status),
        el('div', {}, 'Agent'), el('div', {}, s.agent_snapshot.name + ' v' + s.agent_snapshot.version),
        el('div', {}, 'Sandbox'), el('div', { class: 'mono' }, s.sandbox_id || s.id),
        el('div', {}, 'Created'), el('div', {}, new Date(s.created_at).toLocaleString())));
    } else if (tab === 'events') {
      const { data } = await api(`/sessions/${id}/events?preview=1`);
      panel.append(data.length ? el('table', {},
        el('thead', {}, el('tr', {}, el('th', {}, 'Event'), el('th', {}, 'Preview'), el('th', {}, 'Time'))),
        el('tbody', {}, data.map(e => el('tr', {},
          el('td', { class: 'mono' }, e.type),
          el('td', { class: 'dim' }, e.preview || ''),
          el('td', { class: 'mono dim' }, e.processed_at ? clock(e.processed_at) : pill('queued'))))))
        : el('div', { class: 'empty' }, '(empty)'));
    } else {
      const { data } = await api(`/sessions/${id}/threads`);
      panel.append(data.length ? el('table', {}, el('tbody', {}, data.map(t => el('tr', {},
        el('td', { class: 'mono' }, t.id),
        el('td', {}, t.agent_name),
        el('td', {}, t.parent_thread_id ? 'child' : 'primary'),
        el('td', {}, pill(t.status))))))
        : el('div', { class: 'empty' }, '(empty)'));
    }
  }

  async function tick() {
    s = await api(`/sessions/${id}`);
    renderHead();
    renderTranscript((await api(`/sessions/${id}/transcript`)).data);
    await renderInspector();
  }
  await tick();

  // live: the stream ends itself when the session settles
  const es = new EventSource(`/v1/sessions/${id}/events/stream`);
  es.onmessage = () => {};
  ['session.status_idle', 'agent.message', 'agent.tool_result', 'session.error',
   'session.status_running', 'agent.tool_use'].forEach(t => es.addEventListener(t, tick));
  window.addEventListener('hashchange', () => es.close(), { once: true });
}

// ---------- router ----------
const routes = [
  [/^#\/agents\/(.+)$/, agentDetail, 'agents'],
  [/^#\/agents$/, agentsList, 'agents'],
  [/^#\/sessions\/(.+)$/, sessionDetail, 'sessions'],
  [/^#\/sessions$/, sessionsList, 'sessions'],
];
async function route() {
  const hash = location.hash || '#/sessions';
  const main = $('#main'); main.textContent = '';
  for (const [re, fn, nav] of routes) {
    const m = hash.match(re);
    if (!m) continue;
    document.querySelectorAll('nav a').forEach(a =>
      a.classList.toggle('on', a.dataset.nav === nav));
    try { await fn(main, m[1]); }
    catch (e) { main.append(el('div', { class: 'panel errblk' }, String(e))); }
    return;
  }
  location.hash = '#/sessions';
}
addEventListener('hashchange', route);
route();
