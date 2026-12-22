// A stand-in for agents-platform's HTTP API: the subset the coach uses, same shapes.
import http from 'node:http';
let n = 0; const id = (p) => `${p}_${++n}`;
const agents = []; const sessions = {};
let clock = Date.parse('2026-12-22T00:00:00Z');
const ts = () => new Date(clock += 1).toISOString();
function emit(s, type, extra = {}) { const e = { id: id('sevt'), type, processed_at: ts(), ...extra }; s.events.push(e); return e; }
function turn(s, text) {
  setTimeout(() => {
    emit(s, 'session.status_running');
    emit(s, 'span.model_request_start');
    let reply;
    if (text.startsWith('[App: the person just ended')) reply = JSON.stringify({ talked: 'You want more scope.', decided: 'Stay and grow.', promised: 'Ask to own the migration.', summary: 'Wants scope; will ask to own the migration.', todos: [{ text: 'Ask to own the migration', due: 'Due Fri' }], about: 'Backend engineer, 4 years, wants more scope.' });
    else if (text.startsWith('[App: notes')) reply = 'Hi Riya, good to see you. How did the migration ask go?';
    else reply = `I hear you said: ${text}. What would make it better?`;
    // two agent messages, to check they are joined
    const half = reply.indexOf('. ');
    if (half > 0 && !reply.startsWith('{')) { emit(s, 'agent.message', { content: [{ type: 'text', text: reply.slice(0, half + 1) }] }); emit(s, 'agent.message', { content: [{ type: 'text', text: reply.slice(half + 2) }] }); }
    else emit(s, 'agent.message', { content: [{ type: 'text', text: reply }] });
    emit(s, 'span.model_request_end');
    s.status = 'idle';
    emit(s, 'session.status_idle', { stop_reason: { type: 'end_turn' } });
  }, 300);
}
const json = (res, code, body) => { res.writeHead(code, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)); };
http.createServer(async (req, res) => {
  if (req.headers.authorization !== 'Bearer tok') return json(res, 401, { error: 'unauthorized' });
  const u = new URL(req.url, 'http://x'); let body = '';
  for await (const c of req) body += c; const b = body ? JSON.parse(body) : {};
  let m;
  if (req.method === 'GET' && u.pathname === '/v1/agents') return json(res, 200, { data: agents, next_page: null, has_more: false });
  if (req.method === 'POST' && u.pathname === '/v1/agents') { const a = { id: id('agent'), version: 1, ...b, model: { id: b.model }, archived_at: null }; agents.push(a); return json(res, 201, a); }
  if (req.method === 'POST' && (m = u.pathname.match(/^\/v1\/agents\/([^/]+)$/))) { const a = agents.find((x) => x.id === m[1]); Object.assign(a, b, { model: { id: b.model }, version: a.version + 1 }); return json(res, 200, a); }
  if (req.method === 'POST' && u.pathname === '/v1/sessions') { const s = { id: id('sesn'), status: 'idle', events: [] }; sessions[s.id] = s; return json(res, 201, { id: s.id, status: 'idle' }); }
  if (req.method === 'POST' && (m = u.pathname.match(/^\/v1\/sessions\/([^/]+)\/events$/))) {
    const s = sessions[m[1]]; s.status = 'running';
    const out = b.events.map((e) => { const ev = { id: id('sevt'), type: e.type, processed_at: null, content: e.content }; return ev; });
    setTimeout(() => { for (const ev of out) { ev.processed_at = ts(); s.events.push(ev); } turn(s, b.events[0].content[0].text); }, 50);
    return json(res, 202, { data: out.map(({ id, type }) => ({ id, type, processed_at: null })) });
  }
  if (req.method === 'GET' && (m = u.pathname.match(/^\/v1\/sessions\/([^/]+)\/events\/stream$/))) {
    const s = sessions[m[1]]; let cursor = u.searchParams.get('after');
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    let idle = 0;
    const t = setInterval(() => {
      const fresh = s.events.filter((e) => !cursor || e.processed_at > cursor);
      for (const e of fresh) { cursor = e.processed_at; res.write(`id: ${e.processed_at}\nevent: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`); }
      idle = s.status !== 'running' && !fresh.length ? idle + 1 : 0;
      if (idle > 3) { clearInterval(t); res.end(); }
    }, 100);
    req.on('close', () => clearInterval(t));
    return;
  }
  if (req.method === 'POST' && (m = u.pathname.match(/^\/v1\/sessions\/([^/]+)\/archive$/))) return json(res, 200, { id: m[1] });
  json(res, 404, { error: 'not found' });
}).listen(Number(process.env.FAKE_PORT || 8099), () => console.log('fake platform up'));
