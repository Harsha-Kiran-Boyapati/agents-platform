// Career Coach front end. Voice first: the coach speaks, then listens; you just talk.
// Typing is there as a fallback (keyboard button, or browsers that can't listen).
import { createVoice } from './voice.js';
import { createLive } from './live.js';

const $ = (id) => document.getElementById(id);
const API = new URL('api/', location.href.replace(/[^/]*$/, '')).pathname;
const uid = localStorage.coachUid || (localStorage.coachUid = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)));
let state = { name: '', onboarded: false, todos: [], sessions: [] };
let config = { tts: false, live: false };

const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const toast = (msg) => { const t = $('toast'); t.textContent = msg; t.classList.add('on'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('on'), 4000); };
async function post(path, body) {
  const r = await fetch(API + path, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ uid, ...body }) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
  return r.json();
}
const fmtDate = (ms) => new Date(ms).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });

function show(name) {
  for (const s of document.querySelectorAll('.screen')) s.classList.toggle('on', s.id === name);
  $('tabs').classList.toggle('on', name === 'home' || name === 'history');
  $('tab-home').classList.toggle('on', name === 'home');
  $('tab-history').classList.toggle('on', name === 'history');
  if (name === 'home') renderHome();
  if (name === 'history') renderHistory();
}

// ------------------------------------------------------------ voice
let onTurn = () => {};
const orbBars = [...document.querySelectorAll('#orb span')];
let barTimer = null;
const LABEL = { speaking: 'Coach is speaking', listening: 'Listening…', thinking: 'Thinking…', muted: 'Muted', idle: '' };
let voice; // made after /config, so it knows whether the server has a real voice

function makeVoice() {
  voice = createVoice({
    ttsUrl: config.tts ? API + 'tts' : null,
    onState(s) {
      $('orb').classList.toggle('speaking', s === 'speaking');
      $('call-label').textContent = s === 'listening' && !voice.supported.listen ? 'Your turn. Type below.' : LABEL[s];
      clearInterval(barTimer);
      const anim = (min, max) => orbBars.forEach((b) => (b.style.height = (min + Math.random() * (max - min)) + 'px'));
      if (s === 'speaking') barTimer = setInterval(() => anim(18, 72), 140);
      else if (s === 'listening') barTimer = setInterval(() => anim(10, 30), 220);
      else anim(10, 16);
    },
    onHeard(text) { if (call.on) $('caption').textContent = `"${text}"`; },
    onTurn: (text) => onTurn(text),
    onError(e) {
      if (e.type === 'mic-blocked') { toast('Allow the microphone to talk, or type instead.'); $('typebar').classList.add('on'); }
    },
  });
}

// ------------------------------------------------------------ onboarding, spoken
const QUESTIONS = [
  "What's your role, level and company, and how long have you been there?",
  'What are you proudest of this year, and what changed because of it?',
  'Who above your manager knows your name?',
  'Where do you want to be in two years?',
  "What's one thing you keep putting off learning?",
];
const ob = { step: 0, answers: [], dict: null, waiting: false };
function renderDots() { $('dots').innerHTML = [0, 1, 2, 3, 4, 5].map((i) => `<span class="${i <= ob.step ? 'on' : ''}"></span>`).join(''); }
const cleanName = (t) => t.replace(/^(hi|hello|hey)[,.!]?\s*/i, '').replace(/^(my name is|i am|i'm|it's|call me|you can call me)\s+/i, '').replace(/[.!?,]+$/, '').trim().split(/\s+/).slice(0, 3).join(' ');

function speakThen(text, then) {
  // say a line, and run `then` once it has been spoken (or straight away with no voice)
  const prev = onTurn; onTurn = () => {};
  voice.begin(); // a short conversation, so listening can follow
  voice.interrupt();
  const stop = () => { clearInterval(wait); voice.end(); onTurn = prev; then(); };
  voice.say(text); voice.turnDone();
  const wait = setInterval(() => { if (voice.state !== 'speaking') stop(); }, 150);
}

function obAsk() {
  renderDots();
  $('ob-welcome').style.display = 'none';
  $('ob-q').style.display = 'flex';
  const isName = ob.step === 0;
  $('ob-num').textContent = isName ? 'First, your name' : `Question ${ob.step} of 5`;
  $('ob-text').textContent = isName ? 'What should I call you?' : QUESTIONS[ob.step - 1];
  $('ob-answer').textContent = '';
  $('ob-typed').value = '';
  $('ob-typed').style.display = voice.supported.listen ? 'none' : 'block';
  $('ob-mic').style.display = voice.supported.listen ? 'flex' : 'none';
  $('ob-next').textContent = isName ? 'Continue' : ob.step === 5 ? 'Finish' : 'Next question';
  $('ob-hint').textContent = 'Your coach is asking…';
  const line = isName ? "Hi, I'm your career coach. What should I call you?" : QUESTIONS[ob.step - 1];
  speakThen(line, () => startDictation());
}
function startDictation() {
  if (!voice.supported.listen) { $('ob-hint').textContent = "This browser can't listen, so type your answer"; return; }
  stopDictation();
  $('ob-mic').classList.add('live');
  $('ob-hint').textContent = ob.step === 0 ? 'Listening. Say your name.' : 'Listening. Tap Next when you are done.';
  ob.dict = voice.dictate({
    onText: (t) => { $('ob-answer').textContent = ob.step === 0 ? cleanName(t) : t; },
    onEnd: () => { $('ob-mic').classList.remove('live'); $('ob-hint').textContent = 'Tap the mic to add more'; },
  });
}
function stopDictation() { if (ob.dict) { ob.dict.stop(); ob.dict = null; } $('ob-mic').classList.remove('live'); }
$('ob-begin').onclick = () => {
  if (config.live) return startCall(); // the first session is the onboarding, spoken
  voice.unlock(); ob.step = 0; obAsk();
};
$('ob-mic').onclick = () => { if (ob.dict) stopDictation(); else startDictation(); };
$('ob-next').onclick = async () => {
  stopDictation();
  const answer = (voice.supported.listen ? $('ob-answer').textContent : $('ob-typed').value).trim();
  if (ob.step === 0) {
    if (!answer) { toast('Say or type your name first.'); return voice.supported.listen ? startDictation() : $('ob-typed').focus(); }
    state.name = cleanName(answer) || answer;
  } else ob.answers[ob.step - 1] = answer;
  if (ob.step < 5) { ob.step++; return obAsk(); }
  $('ob-next').disabled = true;
  try {
    await post('onboard', { name: state.name, answers: QUESTIONS.map((q, i) => ({ q, a: ob.answers[i] || '' })) });
    await load();
    // straight into the first conversation: the tap on Finish counts as the gesture
    startCall();
  } catch { toast("Couldn't save that. Try again."); }
  $('ob-next').disabled = false;
};

// ------------------------------------------------------------ home
function renderHome() {
  $('hi').textContent = state.name ? `Hi ${state.name}` : 'Hi';
  const weeks = Math.max(1, Math.ceil((Date.now() - (state.createdAt || Date.now())) / (7 * 864e5)));
  $('week').textContent = `Week ${weeks} with your coach`;
  const last = state.sessions[0];
  $('last').textContent = last ? `Last chat ${fmtDate(last.at)}, ${last.minutes} min` : 'Tap and start talking.';
  const todos = state.todos;
  $('count').textContent = todos.length ? `${todos.filter((t) => t.done).length} of ${todos.length} done` : '';
  $('todos').innerHTML = todos.length ? todos.map((t) => `
    <label class="todo ${t.done ? 'done' : ''}"><input type="checkbox" data-id="${esc(t.id)}" ${t.done ? 'checked' : ''}>
      <span style="flex:1;display:flex;flex-direction:column;gap:2px"><span class="t">${esc(t.text)}</span><span class="d">${esc(t.due)}</span></span></label>`).join('')
    : '<p class="empty">Things you commit to in a session show up here.</p>';
  for (const box of $('todos').querySelectorAll('input')) box.onchange = async () => {
    try { state.todos = (await post('todos/toggle', { id: box.dataset.id })).todos; } catch {}
    renderHome();
  };
}

// ------------------------------------------------------------ call
const call = { on: false, n: 1, t0: 0, timer: null, ctrl: null };
function tick() { const s = Math.floor((Date.now() - call.t0) / 1000); $('clock').textContent = `Session ${call.n} · ${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`; }

async function send(text) {
  if (call.ctrl) call.ctrl.abort();
  voice.interrupt(); voice.thinking();
  $('caption').textContent = `"${text}"`;
  const out = voice.speakStream();
  let shown = '';
  const ctrl = (call.ctrl = new AbortController());
  try {
    const r = await fetch(API + 'call/say', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ uid, text }), signal: ctrl.signal });
    if (r.status === 429) throw new Error('slow_down');
    if (!r.ok || !r.body) throw new Error('coach_unavailable');
    const reader = r.body.getReader(); const dec = new TextDecoder(); let pending = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += dec.decode(value, { stream: true });
      let i;
      while ((i = pending.indexOf('\n\n')) >= 0) {
        const frame = pending.slice(0, i); pending = pending.slice(i + 2);
        const ev = (frame.match(/^event: (.*)$/m) || [])[1];
        const data = (frame.match(/^data: (.*)$/m) || [])[1];
        if (ev === 'error') throw new Error(JSON.parse(data || '""'));
        if (!ev && data) { const d = JSON.parse(data); shown += d; $('caption').textContent = shown.trim(); out.push(d); }
      }
    }
    out.end();
  } catch (err) {
    if (!call.on || err.name === 'AbortError' || ctrl !== call.ctrl) return;
    const msg = String(err.message) === 'slow_down' ? "Let's pause for a bit. You've hit this hour's limit." : 'I lost the connection for a second. Can you say that again?';
    $('caption').textContent = msg;
    voice.say(msg); voice.turnDone();
  }
}
onTurn = (text) => { if (call.on) send(text); };

// ------------------------------------------------------------ live call (Gemini Live)
let live = null;
const LIVE_LABEL = { connecting: 'Connecting…', listening: 'Listening…', speaking: 'Coach is speaking', muted: 'Muted', idle: '', error: "Couldn't connect" };
const ERRORS = {
  mic_blocked: 'Allow the microphone in your browser settings to talk. You can type for now.',
  no_mic: 'No microphone found. You can type for now.',
  mic_failed: "The microphone didn't start. You can type for now.",
  no_balance: 'The voice service is out of credit.',
  no_access: "The voice service isn't enabled for this account yet.",
  busy: 'The voice service is busy. Try again in a minute.',
  slow_down: "Let's pause for a bit. You've hit this hour's limit.",
  disconnected: 'The call dropped. Your note is saved up to here.',
};
function makeLive() {
  live = createLive({
    url: API + 'live?uid=' + encodeURIComponent(uid),
    onState(s) {
      $('orb').classList.toggle('speaking', s === 'speaking');
      $('call-label').textContent = LIVE_LABEL[s] ?? '';
      if (s !== 'speaking' && s !== 'listening') orbBars.forEach((b) => (b.style.height = '12px'));
    },
    onLevel(v) { orbBars.forEach((b, i) => (b.style.height = (10 + v * [30, 55, 70, 50, 32][i]) + 'px')); },
    onCaption(text) { $('caption').textContent = text; },
    onSaid(text) { $('caption').textContent = text; },
    onHeard(text) { $('caption').textContent = `"${text}"`; },
    onTool(name, args) { if (name === 'save_todo' && args.text) toast(`Added to your list: ${args.text}`); },
    onError(e) {
      if (ERRORS[e.code]) toast(ERRORS[e.code]);
      if (/mic/.test(e.code)) { $('typebar').classList.add('on'); $('mute').classList.add('on'); }
      if (e.code === 'disconnected' && call.on) endCall();
    },
  });
}
async function startLiveCall() {
  if (!live) makeLive();
  Object.assign(call, { on: true, t0: Date.now() });
  call.n = (state.sessions?.length || 0) + 1;
  $('mute').classList.remove('on'); $('typebar').classList.remove('on'); $('caption').textContent = '';
  show('call');
  call.timer = setInterval(tick, 1000); tick();
  try { await live.start(); }
  catch (e) {
    call.on = false; clearInterval(call.timer);
    $('call-label').textContent = "Couldn't reach your coach";
    $('caption').textContent = ERRORS[e.code] || 'Check your connection and try again.';
    setTimeout(() => { if (!call.on) show(state.onboarded ? 'home' : 'onboard'); }, 3500);
  }
}
async function endLiveCall() {
  call.on = false; clearInterval(call.timer);
  $('call-label').textContent = 'Writing your note…'; $('caption').textContent = '';
  const note = await live.end();
  await load().catch(() => {});
  if (note && note.n) { renderNote(note); show('note'); } else show('home');
}

async function startCall() {
  if (config.live) return startLiveCall();
  voice.unlock(); voice.begin();
  Object.assign(call, { on: true, t0: Date.now() });
  $('mute').classList.remove('on');
  $('typebar').classList.toggle('on', !voice.supported.listen);
  $('caption').textContent = '';
  show('call'); $('call-label').textContent = 'Connecting…';
  call.timer = setInterval(tick, 1000); tick();
  onTurn = (text) => { if (call.on) send(text); };
  try {
    const r = await post('call/start', {});
    call.n = r.session; tick();
    $('caption').textContent = r.greeting;
    voice.say(r.greeting); voice.turnDone(); // then it listens by itself
  } catch {
    $('call-label').textContent = "Couldn't reach your coach";
    $('caption').textContent = 'Check your connection and try again.';
  }
}
async function endCall() {
  if (!call.on) return;
  if (config.live) return endLiveCall();
  call.on = false; clearInterval(call.timer);
  if (call.ctrl) call.ctrl.abort();
  voice.end();
  $('call-label').textContent = 'Writing your note…'; $('caption').textContent = '';
  try { renderNote(await post('call/end', {})); show('note'); }
  catch { await load(); show('home'); }
}
$('talk').onclick = startCall;
$('hang').onclick = endCall;
$('orb').onclick = () => {
  if (!call.on) return;
  if (config.live) return live.interrupt();
  // tap to interrupt the coach, or to start listening again
  if (call.ctrl) call.ctrl.abort();
  voice.interrupt();
  if (!voice.muted) voice.listen();
};
$('mute').onclick = () => {
  if (config.live) { live.setMuted(!live.muted); $('mute').classList.toggle('on', live.muted); return; }
  voice.setMuted(!voice.muted); $('mute').classList.toggle('on', voice.muted);
};
$('kbd').onclick = () => { $('typebar').classList.toggle('on'); if ($('typebar').classList.contains('on')) $('typed').focus(); };
const sendTyped = () => {
  const v = $('typed').value.trim(); if (!v || !call.on) return; $('typed').value = '';
  if (config.live) { $('caption').textContent = `"${v}"`; return live.sendText(v); }
  send(v);
};
$('send').onclick = sendTyped;
$('typed').onkeydown = (e) => { if (e.key === 'Enter') sendTyped(); };

// ------------------------------------------------------------ note
let lastNote = null;
function renderNote(n) {
  lastNote = n;
  $('note-when').textContent = `Session ${n.n} · ${fmtDate(n.at)} · ${n.minutes} min`;
  const rows = [['We talked about', n.talked], ['You decided', n.decided], ['You promised', n.promised]].filter((r) => r[1]);
  $('note-rows').innerHTML = (rows.length ? rows : [['We talked about', n.summary || 'A short check-in.']])
    .map(([k, v]) => `<div class="row"><span class="k">${esc(k)}</span><span class="v">${esc(v)}</span></div>`).join('');
  $('note-new').innerHTML = n.todos.length ? '<h2 class="h2">New on your list</h2>' + n.todos.map((t) => `
    <div class="newtodo"><span class="box"></span><span style="flex:1;display:flex;flex-direction:column;gap:2px"><span style="font-size:15px;line-height:20px">${esc(t.text)}</span><span class="small">${esc(t.due)}</span></span></div>`).join('') : '';
  $('note-save').textContent = n.todos.length ? 'Add to my list' : 'Done';
}
$('note-save').onclick = async () => {
  try { if (lastNote && lastNote.todos.length) await post('todos/add', { session: lastNote.n }); } catch {}
  await load(); show('home');
};

// ------------------------------------------------------------ history
function renderHistory() {
  const s = state.sessions;
  $('past').innerHTML = s.length ? s.map((x) => `<div class="past"><span class="small">Session ${x.n} · ${esc(fmtDate(x.at))} · ${x.minutes} min</span><span>${esc(x.summary || x.talked)}</span></div>`).join('')
    : '<p class="sub">Your sessions will show up here.</p>';
  const first = s[s.length - 1], latest = s[0];
  if (s.length >= 2 && first.talked && latest.summary) {
    $('then').style.display = 'flex';
    $('then').innerHTML = `<span class="eyebrow">Then and now</span>
      <span style="font-size:15px;line-height:21px"><b>${esc(fmtDate(first.at))}:</b> ${esc(first.talked)}</span>
      <span style="font-size:15px;line-height:21px"><b>Now:</b> ${esc(latest.summary)}</span>`;
  } else $('then').style.display = 'none';
}
$('tab-home').onclick = () => show('home');
$('tab-history').onclick = () => show('history');

// ------------------------------------------------------------ boot
async function load() { state = await (await fetch(API + 'state?uid=' + encodeURIComponent(uid))).json(); }
(async () => {
  try { config = await (await fetch(API + 'config')).json(); } catch {}
  makeVoice();
  try { await load(); } catch { toast("Couldn't reach the server."); }
  if (state.onboarded) show('home'); else { show('onboard'); renderDots(); }
})();
