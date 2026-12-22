// voice.js: listen, speak and turn-taking for voice-first apps. No dependencies, no build.
// Shared by apps (the career coach now, the voice logger next): serve this file and
// `import { createVoice } from './voice.js'`.
//
//   const v = createVoice({ ttsUrl: 'api/tts', onState, onHeard, onTurn });
//   button.onclick = () => { v.unlock(); v.say('Hi, what is on your mind?'); v.turnDone(); };
//
// Turn-taking: the app speaks (say / speakStream), calls turnDone() when its reply is
// complete, and once the last sentence has been spoken the voice starts listening by
// itself. When the person stops talking, onTurn(text) fires with what they said. Tap to
// interrupt: interrupt() drops what is left to say and listens at once.
//
// Listening uses the browser's speech recognition (Chrome, Edge, Safari; not Firefox).
// Speaking uses `ttsUrl` if given (a server endpoint that turns text into audio, e.g. a
// Deepgram or ElevenLabs proxy), and falls back to the browser's own voice.

export function createVoice({
  lang = 'en-US',
  ttsUrl = null,
  autoListen = true,
  onState = () => {},
  onHeard = () => {},
  onTurn = () => {},
  onError = () => {},
} = {}) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const synth = 'speechSynthesis' in window ? window.speechSynthesis : null;
  const supported = { listen: !!SR, speak: !!synth || !!ttsUrl };

  let state = 'idle';
  let muted = false;
  let active = false;       // a conversation is on
  let queue = [];           // sentences waiting to be spoken
  let speaking = false;
  let replyDone = true;     // the app has finished its reply
  let rec = null;
  let audio = null;         // the <audio> element for server speech
  let gen = 0;              // bumps on interrupt, so stale audio callbacks do nothing
  let serverTts = !!ttsUrl;
  let browserVoice = null;

  function setState(s) { if (s !== state) { state = s; onState(s); } }

  function pickBrowserVoice() {
    if (!synth) return;
    const vs = synth.getVoices().filter((v) => v.lang?.toLowerCase().startsWith(lang.slice(0, 2).toLowerCase()));
    const pref = [/natural/i, /premium|enhanced/i, /Google UK English Female/i, /Google US English/i, /Samantha/i, /Karen|Moira|Tessa|Serena|Daniel/i];
    browserVoice = pref.map((re) => vs.find((v) => re.test(v.name))).find(Boolean) || vs.find((v) => v.default) || vs[0] || null;
  }
  if (synth) { pickBrowserVoice(); synth.onvoiceschanged = pickBrowserVoice; }

  // ---------------------------------------------------------------- speaking
  const prefetch = new Map(); // sentence -> Promise<objectURL>
  function fetchAudio(text) {
    if (!prefetch.has(text)) {
      prefetch.set(text, fetch(ttsUrl, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ text }) })
        .then((r) => { if (!r.ok) throw new Error('tts ' + r.status); return r.blob(); })
        .then((b) => URL.createObjectURL(b)));
    }
    return prefetch.get(text);
  }

  function speakBrowser(text, done) {
    if (!synth) return done();
    const u = new SpeechSynthesisUtterance(text);
    if (browserVoice) u.voice = browserVoice;
    u.lang = lang; u.rate = 1.02;
    u.onend = u.onerror = done;
    synth.speak(u);
  }

  async function speakServer(text, done, myGen) {
    try {
      const url = await fetchAudio(text);
      if (queue[0]) fetchAudio(queue[0]).catch(() => {}); // warm the next sentence
      if (myGen !== gen) return;
      audio = audio || new Audio();
      audio.src = url;
      audio.onended = audio.onerror = () => { prefetch.delete(text); URL.revokeObjectURL(url); done(); };
      await audio.play();
    } catch (err) {
      if (myGen !== gen) return;
      serverTts = false; // fall back for the rest of the session
      onError({ type: 'tts', err });
      speakBrowser(text, done);
    }
  }

  function pump() {
    if (speaking) return;
    const next = queue.shift();
    if (!next) {
      if (replyDone && active && autoListen && !muted) listen();
      else if (replyDone && muted) setState('muted');
      return;
    }
    if (!supported.speak) return pump();
    speaking = true;
    stopListening();
    setState('speaking');
    const myGen = gen;
    const done = () => { if (myGen !== gen) return; speaking = false; pump(); };
    if (serverTts) speakServer(next, done, myGen); else speakBrowser(next, done);
  }

  function say(text) {
    const t = String(text || '').trim();
    if (!t) return;
    queue.push(t);
    if (serverTts && queue.length === 1 && !speaking) fetchAudio(t).catch(() => {});
    pump();
  }

  // Feed a reply as it streams in; whole sentences are spoken as soon as they arrive.
  function speakStream() {
    replyDone = false;
    let buf = '';
    const myGen = gen;
    const flush = (all) => {
      for (;;) {
        const m = buf.match(/^([\s\S]*?[.!?…])(\s+)/);
        if (!m) break;
        say(m[1]); buf = buf.slice(m[0].length);
      }
      if (all) { say(buf); buf = ''; }
    };
    return {
      push(delta) { if (myGen === gen) { buf += delta; flush(false); } },
      end() { if (myGen === gen) { flush(true); turnDone(); } },
    };
  }

  function turnDone() { replyDone = true; if (!speaking) pump(); }

  function interrupt() {
    gen++;
    queue = []; prefetch.clear();
    speaking = false; replyDone = true;
    if (synth) synth.cancel();
    if (audio) { audio.pause(); audio.removeAttribute('src'); }
  }

  // ---------------------------------------------------------------- listening
  function listen() {
    if (!active || muted) { setState(muted ? 'muted' : 'idle'); return; }
    if (!SR) { setState('listening'); return; } // the app shows a text box instead
    stopListening();
    const r = new SR(); rec = r;
    r.lang = lang; r.continuous = false; r.interimResults = true;
    let finalText = '';
    r.onresult = (e) => {
      let interim = ''; finalText = '';
      for (let i = 0; i < e.results.length; i++) {
        if (e.results[i].isFinal) finalText += e.results[i][0].transcript; else interim += e.results[i][0].transcript;
      }
      onHeard((finalText + interim).trim());
    };
    r.onerror = (e) => {
      if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
        muted = true; onError({ type: 'mic-blocked' }); setState('muted');
      }
    };
    r.onend = () => {
      if (rec !== r) return;
      rec = null;
      if (!active || muted || speaking) return;
      const said = finalText.trim();
      if (said) { setState('thinking'); onTurn(said); }
      else listen(); // heard nothing: keep listening
    };
    try { r.start(); setState('listening'); } catch { setState('listening'); }
  }
  function stopListening() { const r = rec; rec = null; if (r) { try { r.abort(); } catch {} } }

  // Free-form dictation (for answers or log entries): keeps listening until stop().
  function dictate({ onText = () => {}, onEnd = () => {} } = {}) {
    if (!SR) { onEnd(''); return { stop() {} }; }
    interrupt(); stopListening();
    let base = '', current = '', stopped = false, r = null;
    const start = () => {
      r = new SR(); r.lang = lang; r.continuous = true; r.interimResults = true;
      r.onresult = (e) => {
        let t = '';
        for (let i = 0; i < e.results.length; i++) t += e.results[i][0].transcript;
        current = t; onText((base + ' ' + current).trim());
      };
      r.onerror = (e) => { if (e.error === 'not-allowed') { stopped = true; onError({ type: 'mic-blocked' }); } };
      // Safari and Chrome end long dictation on their own; carry on until stop()
      r.onend = () => { base = (base + ' ' + current).trim(); current = ''; if (stopped) onEnd(base); else start(); };
      try { r.start(); } catch { stopped = true; onEnd(base); }
    };
    start();
    return { stop() { stopped = true; try { r.stop(); } catch { onEnd(base); } } };
  }

  return {
    supported,
    get state() { return state; },
    get muted() { return muted; },
    // Call inside the tap that starts a conversation: browsers only allow sound and the
    // mic after a gesture (iOS Safari is strict about this).
    unlock() {
      if (synth) { synth.cancel(); synth.speak(new SpeechSynthesisUtterance('')); }
      if (ttsUrl) { audio = audio || new Audio(); audio.muted = true; audio.play().catch(() => {}); audio.muted = false; }
    },
    begin() { active = true; muted = false; serverTts = !!ttsUrl; setState('thinking'); },
    end() { active = false; interrupt(); stopListening(); setState('idle'); },
    say, speakStream, turnDone, interrupt, listen, stopListening, dictate,
    setMuted(m) {
      muted = !!m;
      if (muted) { stopListening(); if (!speaking) setState('muted'); }
      else if (!speaking && replyDone) listen();
    },
    thinking() { stopListening(); setState('thinking'); },
  };
}
