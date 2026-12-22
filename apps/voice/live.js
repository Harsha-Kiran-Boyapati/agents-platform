// live.js: browser half of a live voice conversation (see realtime-relay.js). Streams the mic
// to the app's relay and plays the voice that comes back, with barge-in. No dependencies.
// Shared by apps: the career coach now, the voice logger next.
//
//   import { createLive } from './live.js';
//   const live = createLive({ url: 'api/live?uid=…', onState, onCaption, onSaid, onTool, onError });
//   talkButton.onclick = () => live.start();      // inside the tap: mic prompt + audio unlock
//   live.sendText('typed fallback'); live.setMuted(true);
//   const result = await live.end();               // whatever the app's onEnd returned
//
// States: 'connecting' -> 'listening' <-> 'speaking'; 'muted'; 'idle'; 'error'.

const RATE = 24000;
const WORKLET = `
class Pcm24k extends AudioWorkletProcessor {
  constructor() { super(); this.buf = []; this.ratio = sampleRate / ${RATE}; this.pos = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (; this.pos < ch.length; this.pos += this.ratio) {
      const i = Math.floor(this.pos), f = this.pos - i;
      const a = ch[i], b = i + 1 < ch.length ? ch[i + 1] : a;
      this.buf.push(a + (b - a) * f);
    }
    this.pos -= ch.length;
    if (this.buf.length >= ${RATE / 25}) {            // ~40 ms
      const out = new Int16Array(this.buf.length); let sum = 0;
      for (let k = 0; k < this.buf.length; k++) {
        const s = Math.max(-1, Math.min(1, this.buf[k])); sum += s * s;
        out[k] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      this.port.postMessage({ pcm: out.buffer, rms: Math.sqrt(sum / this.buf.length) }, [out.buffer]);
      this.buf = [];
    }
    return true;
  }
}
registerProcessor('pcm24k', Pcm24k);`;

const b64 = (buf) => { let s = ''; const u = new Uint8Array(buf); for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); };
const unb64 = (str) => { const s = atob(str); const u = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i); return u.buffer; };

export function createLive({
  url,
  onState = () => {},
  onCaption = () => {},   // (text so far of the current spoken reply)
  onSaid = () => {},      // (whole reply text, once it's done)
  onHeard = () => {},     // (what the person said, if the model provides it)
  onTool = () => {},      // (name, args), after the server ran it
  onLevel = () => {},     // (0..1) mic or voice loudness, for a meter
  onError = () => {},     // ({ code, message })
} = {}) {
  let ws = null, ctx = null, stream = null, src = null, node = null, sink = null;
  let state = 'idle', muted = false, live = false;
  let playing = [], nextTime = 0, caption = '';
  let resultWait = null;
  const supported = !!(navigator.mediaDevices?.getUserMedia && window.AudioWorkletNode && window.WebSocket);

  const setState = (s) => { if (s !== state) { state = s; onState(s); } };
  const idleState = () => (muted ? 'muted' : 'listening');

  function play(buf) {
    if (!ctx) return;
    const i16 = new Int16Array(buf); const f32 = new Float32Array(i16.length); let sum = 0;
    for (let i = 0; i < i16.length; i++) { f32[i] = i16[i] / 0x8000; sum += f32[i] * f32[i]; }
    const ab = ctx.createBuffer(1, f32.length, RATE); ab.copyToChannel(f32, 0);
    const n = ctx.createBufferSource(); n.buffer = ab; n.connect(ctx.destination);
    const t = Math.max(ctx.currentTime + 0.04, nextTime); n.start(t); nextTime = t + ab.duration;
    playing.push(n); n.onended = () => { playing = playing.filter((x) => x !== n); };
    onLevel(Math.min(1, Math.sqrt(sum / Math.max(1, f32.length)) * 3));
    setState('speaking');
  }
  function stopPlayback() { for (const n of playing) { try { n.stop(); } catch {} } playing = []; nextTime = 0; }
  const ticker = setInterval(() => { if (live && state === 'speaking' && ctx && ctx.currentTime >= nextTime) setState(idleState()); }, 120);

  async function startMic() {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    if (!ctx.__worklet) { await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }))); ctx.__worklet = true; }
    src = ctx.createMediaStreamSource(stream);
    node = new AudioWorkletNode(ctx, 'pcm24k');
    node.port.onmessage = (e) => {
      if (muted || !live || ws?.readyState !== 1) return;
      if (state !== 'speaking') onLevel(Math.min(1, e.data.rms * 4));
      ws.send(JSON.stringify({ t: 'audio', d: b64(e.data.pcm) }));
    };
    sink = ctx.createGain(); sink.gain.value = 0;
    src.connect(node); node.connect(sink); sink.connect(ctx.destination);
  }
  function stopMic() {
    try { src?.disconnect(); node?.disconnect(); sink?.disconnect(); } catch {}
    stream?.getTracks().forEach((t) => t.stop());
    stream = src = node = sink = null;
  }

  function connect() {
    return new Promise((resolve, reject) => {
      const abs = new URL(url, location.href); abs.protocol = abs.protocol === 'https:' ? 'wss:' : 'ws:';
      const sock = new WebSocket(abs.href); ws = sock;
      let opened = false;
      sock.onmessage = (ev) => {
        let m; try { m = JSON.parse(ev.data); } catch { return; }
        switch (m.t) {
          case 'ready': opened = true; setState(idleState()); resolve(); break;
          case 'audio': if (live) play(unb64(m.d)); break;
          case 'say': caption += m.d; onCaption(caption.trim()); break;
          case 'said': onSaid(m.text); caption = ''; break;
          case 'interrupt': stopPlayback(); caption = ''; setState(idleState()); break;
          case 'heard': onHeard(m.text); break;
          case 'tool': onTool(m.name, m.args); break;
          case 'result': resultWait?.(m.data); resultWait = null; break;
          case 'error': onError({ code: m.code, message: m.message }); if (!opened) reject(Object.assign(new Error(m.message || m.code), { code: m.code })); break;
          case 'closed': break;
        }
      };
      sock.onerror = () => { if (!opened) reject(Object.assign(new Error('could not connect'), { code: 'connect_failed' })); };
      sock.onclose = () => {
        if (ws !== sock) return;
        if (!opened) reject(Object.assign(new Error('closed'), { code: 'connect_failed' }));
        resultWait?.(null); resultWait = null;
        if (live) { live = false; stopMic(); stopPlayback(); setState('idle'); onError({ code: 'disconnected', message: 'The conversation ended.' }); }
      };
    });
  }

  return {
    supported,
    get state() { return state; },
    get muted() { return muted; },
    // Inside the tap that starts talking: browsers allow the mic and sound only after one.
    async start() {
      muted = false; caption = ''; setState('connecting');
      ctx = ctx || new AudioContext({ sampleRate: RATE });
      await ctx.resume();
      // No mic (blocked or missing) still gives a typed conversation with a spoken reply.
      let micError = null;
      try { await startMic(); }
      catch (err) { micError = err.name === 'NotAllowedError' ? 'mic_blocked' : err.name === 'NotFoundError' ? 'no_mic' : 'mic_failed'; }
      try {
        live = true;
        await connect();
      } catch (err) {
        live = false; stopMic(); try { ws?.close(); } catch {}
        setState('error');
        throw Object.assign(err, { code: err.code || 'connect_failed' });
      }
      if (micError) { muted = true; setState('muted'); onError({ code: micError, message: 'No microphone' }); }
      return { mic: !micError };
    },
    sendText(text) { if (ws?.readyState === 1 && text) { stopPlayback(); ws.send(JSON.stringify({ t: 'text', text })); setState('speaking'); } },
    interrupt() { stopPlayback(); caption = ''; setState(idleState()); },
    setMuted(m) { muted = !!m; if (state !== 'speaking' && state !== 'connecting') setState(idleState()); },
    // Hang up. Resolves with what the server's onEnd returned (e.g. the session note).
    end(ms = 20000) {
      live = false; stopMic(); stopPlayback(); setState('idle');
      if (ws?.readyState !== 1) return Promise.resolve(null);
      return new Promise((res) => {
        const t = setTimeout(() => { resultWait = null; res(null); }, ms);
        resultWait = (d) => { clearTimeout(t); res(d); };
        ws.send(JSON.stringify({ t: 'end' }));
      });
    },
    destroy() { clearInterval(ticker); live = false; stopMic(); try { ws?.close(); } catch {} ctx?.close(); ctx = null; },
  };
}
