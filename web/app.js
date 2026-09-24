'use strict';
const $ = (s, r = document) => r.querySelector(s);
const el = (t, a = {}, ...kids) => {
  const n = document.createElement(t);
  for (const [k, v] of Object.entries(a)) {
    if (v == null) continue;
    if (k === 'class') n.className = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) n.append(c.nodeType ? c : String(c));
  return n;
};
const api = async (path, opts) => {
  const r = await fetch('/v1' + path, opts && {
    method: opts.method || 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify(opts.body),
  });
  if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 200)}`);
  return r.json();
};
const ago = (iso) => {
  if (!iso) return '—';
  const s = (Date.now() - new Date(iso)) / 1000;
  return s < 45 ? 'just now' : s < 3600 ? `${s / 60 | 0}m ago`
    : s < 86400 ? `${s / 3600 | 0}h ago` : new Date(iso).toLocaleDateString();
};
const clock = (iso) => iso ? new Date(iso).toLocaleTimeString([], { hour12: false }) : '';
const num = (n) => n >= 1000 ? (n / 1000).toFixed(n >= 10000 ? 0 : 1) + 'k' : String(n || 0);
const short = (id) => id.length > 14 ? id.slice(0, 9) + '…' + id.slice(-4) : id;
const initials = (s) => (s || '?').replace(/[^a-z0-9]/gi, ' ').trim().split(/\s+/)
  .slice(0, 2).map(w => w[0]).join('').toUpperCase();
const dot = (s) => el('span', { class: `dot ${s}`, title: s });
const go = (h) => location.hash = h;

function modal(title, fields, onSave) {
  const inputs = {};
  const body = fields.map(f => {
    const i = el(f.long ? 'textarea' : 'input', { placeholder: f.ph || '' });
    inputs[f.key] = i;
    return el('div', { class: 'field' }, el('label', {}, f.label), i);
  });
  const scrim = el('div', { class: 'scrim', onclick: (e) => e.target === scrim && scrim.remove() },
    el('div', { class: 'modal' }, el('h2', {}, title), body,
      el('div', { class: 'row', style: 'justify-content:flex-end;margin-top:6px' },
        el('button', { onclick: () => scrim.remove() }, 'Cancel'),
        el('button', {
          class: 'primary', onclick: async (e) => {
            e.target.disabled = true;
            try { await onSave(Object.fromEntries(
              Object.entries(inputs).map(([k, i]) => [k, i.value.trim()]))); scrim.remove(); }
            catch (err) { e.target.disabled = false; alert(err.message); }
          }
        }, 'Create'))));
  document.body.append(scrim);
  Object.values(inputs)[0].focus();
}

// ---------- agents ----------
async function agentsList(main) {
  const { data } = await api('/agents');
  main.append(
    el('div', { class: 'page' },
      el('div', {}, el('h1', {}, 'Agents'),
        el('p', { class: 'sub' }, 'A versioned definition: model, prompt, tools.')),
      el('button', { class: 'primary', onclick: newAgent }, 'New agent')),
    data.length ? el('div', { class: 'list' }, data.map(a =>
      el('div', { class: 'item', onclick: () => go(`#/agents/${a.id}`) },
        el('div', { class: 'avatar' }, initials(a.name)),
        el('div', { class: 'main' },
          el('div', { class: 'l1' }, a.name, el('span', { class: 'tag' }, 'v' + a.version)),
          el('div', { class: 'l2' }, el('span', { class: 'mono' }, a.model.id),
            '·', short(a.id))),
        el('div', { class: 'right' }, ago(a.created_at)))))
      : el('div', { class: 'list' }, el('div', { class: 'empty' },
        el('p', {}, 'No agents yet. An agent is the definition a session runs.'),
        el('button', { class: 'primary', onclick: newAgent }, 'New agent'))));
}

const newAgent = () => modal('New agent', [
  { key: 'name', label: 'Name', ph: 'researcher' },
  { key: 'system', label: 'System prompt', ph: 'You are terse. Use bash when asked.', long: 1 },
], async (v) => {
  if (!v.name) throw new Error('name is required');
  const a = await api('/agents', { body: { name: v.name, system: v.system || null } });
  // navigate on the next tick: routing from inside onSave left the scrim
  // stranded, because its removal ran after a re-render that never returned
  setTimeout(() => go(`#/agents/${a.id}`), 0);
});

async function agentDetail(main, id) {
  const a = await api(`/agents/${id}`);
  const list = (await api(`/sessions?agent_id=${id}`)).data;
  let raw = false;
  const body = el('div', { class: 'panel' });
  const draw = () => {
    body.textContent = '';
    body.append(el('h2', {}, raw ? 'Raw' : 'Configuration'),
      raw ? el('pre', {}, JSON.stringify(a, null, 2))
        : el('dl', { class: 'kv' },
          el('dt', {}, 'Model'), el('dd', { class: 'mono' }, a.model.id),
          el('dt', {}, 'Version'), el('dd', {}, String(a.version)),
          el('dt', {}, 'Tools'), el('dd', { class: 'mono' },
            a.tools.length ? a.tools.map(t => t.name || t.type).join(', ') : 'bash'),
          el('dt', {}, 'System'), el('dd', {}, a.system || '—')));
  };
  draw();
  main.append(
    el('div', { class: 'page' },
      el('div', {}, el('h1', {}, a.name),
        el('p', { class: 'sub' }, el('span', { class: 'mono' }, a.id), ' · updated ', ago(a.updated_at))),
      el('div', { class: 'row' },
        el('button', { class: 'ghost', onclick: () => { raw = !raw; draw(); } }, raw ? 'Rendered' : 'Raw'),
        el('button', {
          class: 'primary', onclick: async () => {
            const s = await api('/sessions', { body: { agent: a.id } });
            go(`#/sessions/${s.id}`);
          }
        }, 'Start session'))),
    body,
    el('div', { class: 'panel' }, el('h2', {}, `Sessions (${list.length})`),
      list.length ? list.map(s => el('div', { class: 'item', style: 'padding:9px 0',
        onclick: () => go(`#/sessions/${s.id}`) },
        dot(s.status),
        el('div', { class: 'main' }, el('div', { class: 'l1' },
          s.title || el('span', { class: 'untitled' }, 'Untitled')),
          el('div', { class: 'l2' }, short(s.id))),
        el('div', { class: 'right' }, ago(s.created_at))))
        : el('div', { class: 'empty' }, 'No sessions from this agent yet.')));
}

// ---------- sessions ----------
async function sessionsList(main) {
  const { data } = await api('/sessions');
  main.append(
    el('div', { class: 'page' },
      el('div', {}, el('h1', {}, 'Sessions'),
        el('p', { class: 'sub' }, 'One workspace and its log. Steer a run, or read one back.')),
      el('button', {
        onclick: async () => {
          const ags = (await api('/agents')).data;
          if (!ags.length) return newAgent();
          const s = await api('/sessions', { body: { agent: ags[0].id } });
          go(`#/sessions/${s.id}`);
        }
      }, 'New session')),
    data.length ? el('div', { class: 'list' }, data.map(s =>
      el('div', { class: 'item', onclick: () => go(`#/sessions/${s.id}`) },
        dot(s.status),
        el('div', { class: 'main' },
          el('div', { class: 'l1' },
            s.title || el('span', { class: 'untitled' }, 'Untitled'),
            s.status !== 'idle' && el('span', { class: `tag ${s.status}` }, s.status)),
          el('div', { class: 'l2' }, s.agent_name, '·', short(s.id))),
        el('div', { class: 'right' },
          (s.usage.input_tokens || s.usage.output_tokens)
            ? el('b', {}, `${num(s.usage.input_tokens)} / ${num(s.usage.output_tokens)}`) : null,
          ago(s.created_at)))))
      : el('div', { class: 'list' }, el('div', { class: 'empty' },
        el('p', {}, 'No sessions yet. Start one from an agent.'),
        el('button', { class: 'primary', onclick: () => go('#/agents') }, 'Go to agents'))));
}

async function sessionDetail(main, id) {
  let s = await api(`/sessions/${id}`);
  const head = el('div', { class: 'shead' }), thread = el('div', { class: 'thread' }),
    side = el('div', { class: 'side' }), foot = el('div');
  main.append(head, el('div', { class: 'cols' }, el('div', {}, thread, foot), side));

  const drawHead = () => {
    head.textContent = '';
    head.append(
      el('div', { class: 'page', style: 'margin-bottom:0' },
        el('div', {},
          el('div', { class: 'title' }, dot(s.status),
            el('h1', {}, s.title || 'Untitled'),
            s.status !== 'idle' && el('span', { class: `tag ${s.status}` }, s.status)),
          el('div', { class: 'meta' }, s.agent_snapshot.name, ' · ',
            el('span', { class: 'mono' }, s.agent_snapshot.model.id))),
        el('button', {
          class: 'ghost', onclick: async () => {
            const t = prompt('Session title', s.title || ''); if (t == null) return;
            await api(`/sessions/${id}`, { body: { title: t } }); tick();
          }
        }, 'Rename')),
      el('div', { class: 'stats' },
        el('div', {}, el('b', {}, `${num(s.usage.input_tokens)} / ${num(s.usage.output_tokens)}`), 'tokens in / out'),
        el('div', {}, el('b', {}, ago(s.created_at)), 'created'),
        el('div', {}, el('b', {}, ago(s.updated_at)), 'last activity')));
  };

  const drawThread = (blocks) => {
    thread.textContent = '';
    if (!blocks.length) thread.append(el('div', { class: 'empty' },
      'Nothing yet — send the agent a message below.'));
    for (const b of blocks) {
      if (b.kind === 'gap') thread.append(el('div', { class: 'gap' }, `${Math.round(b.seconds)}s later`));
      else if (b.kind === 'error') thread.append(el('div', { class: 'errbox' },
        el('b', {}, 'Error'), b.preview));
      else if (b.kind === 'terminated') thread.append(el('div', { class: 'ended' }, 'Session terminated'));
      else if (b.kind === 'queued') thread.append(el('div', { class: 'turn user' },
        el('div', { class: 'who' }, el('span', { class: 'avatar' }, 'U'), 'You',
          el('span', { class: 'tag queued' }, 'queued')),
        el('div', { class: 'say' }, b.preview)));
      else {
        const isUser = b.speaker === 'user';
        const t = el('div', { class: `turn ${b.speaker}` },
          el('div', { class: 'who' },
            el('span', { class: 'avatar' }, isUser ? 'U' : initials(s.agent_snapshot.name)),
            isUser ? 'You' : s.agent_snapshot.name,
            el('span', { class: 'at' }, clock(b.at))));
        let pendingTool = null;
        for (const i of b.items) {
          if (i.type === 'agent.tool_use') {
            const cmd = (i.preview.match(/"command":\s*"((?:[^"\\]|\\.)*)"/) || [, i.preview])[1];
            pendingTool = el('div', { class: 'tool' }, el('div', { class: 'cmd' }, cmd));
            t.append(pendingTool);
          } else if (i.type === 'agent.tool_result') {
            const err = i.preview.startsWith('error: ');
            const out = el('div', { class: 'out' }, err ? i.preview.slice(7) : i.preview);
            if (pendingTool) { pendingTool.append(out); if (err) pendingTool.classList.add('err'); }
            else t.append(el('div', { class: 'tool' + (err ? ' err' : '') }, out));
            pendingTool = null;
          } else if (i.type !== 'agent.thinking') {
            t.append(el('div', { class: 'say' }, i.preview));
          }
        }
        thread.append(t);
      }
    }
    if (s.status === 'running')
      thread.append(el('div', { class: 'working' }, dot('running'), 'Working…'));
  };

  const drawFoot = () => {
    foot.textContent = '';
    if (s.status === 'terminated' || s.archived_at) {
      foot.append(el('div', { class: 'locked' }, 'Session ended — no further input.'));
      return;
    }
    const ta = el('textarea', { rows: '1', placeholder: 'Send a message to the agent' });
    const send = async () => {
      const text = ta.value.trim(); if (!text) return;
      ta.value = ''; ta.style.height = 'auto';
      await api(`/sessions/${id}/events`, {
        body: { events: [{ type: 'user.message', content: [{ type: 'text', text }] }] }
      });
      tick();
    };
    ta.addEventListener('input', () => {
      ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 160) + 'px';
    });
    ta.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
    });
    foot.append(el('div', { class: 'composer' }, ta,
      el('button', { class: 'primary', onclick: send }, 'Send')),
      el('div', { class: 'hint' }, 'Enter to send · Shift+Enter for a new line'));
  };

  let tab = 'session';
  const drawSide = async () => {
    side.textContent = '';
    const tabs = el('div', { class: 'tabs' });
    for (const t of ['session', 'events', 'threads'])
      tabs.append(el('button', { class: t === tab ? 'on' : '', onclick: () => { tab = t; drawSide(); } }, t));
    const body = el('div', { class: 'body' });
    side.append(tabs, body);
    if (tab === 'session') {
      body.append(el('dl', { class: 'kv' },
        el('dt', {}, 'ID'), el('dd', { class: 'mono' }, s.id),
        el('dt', {}, 'Status'), el('dd', {}, s.status),
        el('dt', {}, 'Agent'), el('dd', {}, `${s.agent_snapshot.name} v${s.agent_snapshot.version}`),
        el('dt', {}, 'Sandbox'), el('dd', { class: 'mono' }, s.sandbox_id || '—'),
        el('dt', {}, 'Created'), el('dd', {}, new Date(s.created_at).toLocaleString())));
    } else if (tab === 'events') {
      const { data } = await api(`/sessions/${id}/events?preview=1`);
      body.append(data.length ? data.map(e => el('div', {
        class: 'evrow ' + (e.type.startsWith('span.') ? 'span'
          : e.type.startsWith('session.') ? 'status' : 'agent')
      },
        el('span', { class: 'ty' }, e.type),
        el('span', { class: 'tm' }, e.processed_at ? clock(e.processed_at)
          : el('span', { class: 'tag queued' }, 'queued')),
        e.preview && el('span', { class: 'pv' }, e.preview)))
        : el('div', { class: 'empty' }, '(empty)'));
    } else {
      const { data } = await api(`/sessions/${id}/threads`);
      body.append(data.length ? data.map(t => el('div', { class: 'evrow' },
        el('span', { class: 'ty' }, t.agent_name),
        el('span', { class: 'tm' }, t.parent_thread_id ? 'child' : 'primary'),
        el('span', { class: 'pv' }, short(t.id) + ' · ' + t.status)))
        : el('div', { class: 'empty' }, '(empty)'));
    }
  };

  async function tick() {
    s = await api(`/sessions/${id}`);
    drawHead(); drawThread((await api(`/sessions/${id}/transcript`)).data);
    drawFoot(); await drawSide();
  }
  await tick();

  const es = new EventSource(`/v1/sessions/${id}/events/stream`);
  ['session.status_idle', 'session.status_running', 'agent.message', 'agent.tool_use',
   'agent.tool_result', 'session.error', 'session.status_terminated']
    .forEach(t => es.addEventListener(t, tick));
  addEventListener('hashchange', () => es.close(), { once: true });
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
    const m = hash.match(re); if (!m) continue;
    document.querySelectorAll('nav a').forEach(a => a.classList.toggle('on', a.dataset.nav === nav));
    try { await fn(main, m[1]); }
    catch (e) { main.append(el('div', { class: 'errbox' }, el('b', {}, 'Error'), String(e.message))); }
    return;
  }
  go('#/sessions');
}
addEventListener('hashchange', route);
route();
