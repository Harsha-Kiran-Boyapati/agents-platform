// listen.js: browser half of live speech-to-text (see transcribe-relay.js). Streams the mic to
// the app's relay and hands back the words as they are heard. Nothing is played back.
// Used by apps/logit. Same mic pipeline as live.js (PCM16, 24 kHz, mono).
//
//   import { createListener } from './listen.js';
//   const l = createListener({ url: 'api/listen?lang=en', onPartial, onFinal, onState, onError });
//   button.onclick = () => l.start();     // inside the tap: the mic prompt needs one
//   const lastWords = await l.stop();     // commits what is left, waits briefly for its text
//
// onFinal(text) fires each time the transcriber settles a stretch of speech (at each pause).
// States: 'connecting' -> 'listening' -> 'idle'; 'error'.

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
    if (this.buf.length >= ${RATE / 10}) {            // ~100 ms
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
registerProcessor('pcm24k-listen', Pcm24k);`;

const b64 = (buf) => { let s = ''; const u = new Uint8Array(buf); for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); };

export function createListener({
  url,
  onPartial = () => {},  // (text of the stretch being heard now)
  onFinal = () => {},    // (settled text of one stretch)
  onState = () => {},
  onLevel = () => {},    // (0..1) mic loudness, for a meter
  onError = () => {},    // ({ code, message })
} = {}) {
  let ws = null, ctx = null, stream = null, src = null, node = null, sink = null;
  let state = 'idle', on = false, finalWait = null;
  const supported = !!(navigator.mediaDevices?.getUserMedia && window.AudioWorkletNode && window.WebSocket);
  const setState = (s) => { if (s !== state) { state = s; onState(s); } };

  async function startMic() {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    if (!ctx.__listenWorklet) { await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }))); ctx.__listenWorklet = true; }
    src = ctx.createMediaStreamSource(stream);
    node = new AudioWorkletNode(ctx, 'pcm24k-listen');
    node.port.onmessage = (e) => {
      if (!on || ws?.readyState !== 1) return;
      onLevel(Math.min(1, e.data.rms * 4));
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
        if (m.t === 'ready') { opened = true; setState('listening'); resolve(); }
        else if (m.t === 'partial') onPartial(m.text || '');
        else if (m.t === 'final') { onFinal(m.text); finalWait?.(); }
        else if (m.t === 'error') { onError({ code: m.code, message: m.message }); if (!opened) reject(Object.assign(new Error(m.message || m.code), { code: m.code })); }
      };
      sock.onerror = () => { if (!opened) reject(Object.assign(new Error('could not connect'), { code: 'connect_failed' })); };
      sock.onclose = () => {
        if (ws !== sock) return;
        if (!opened) reject(Object.assign(new Error('closed'), { code: 'connect_failed' }));
        finalWait?.();
        if (on) { on = false; stopMic(); setState('idle'); onError({ code: 'disconnected', message: 'Listening stopped.' }); }
      };
    });
  }

  return {
    supported,
    get state() { return state; },
    // Inside the tap that starts listening.
    async start() {
      setState('connecting');
      ctx = ctx || new AudioContext({ sampleRate: RATE });
      await ctx.resume();
      try { await startMic(); }
      catch (err) {
        setState('error');
        throw Object.assign(err, { code: err.name === 'NotAllowedError' ? 'mic_blocked' : err.name === 'NotFoundError' ? 'no_mic' : 'mic_failed' });
      }
      on = true;
      try { await connect(); }
      catch (err) { on = false; stopMic(); try { ws?.close(); } catch {} setState('error'); throw err; }
    },
    // Stop the mic, settle what is left, and close. Resolves once the last text is in (or 2.5 s).
    async stop() {
      if (!on) return;
      on = false; stopMic();
      if (ws?.readyState === 1) {
        await new Promise((res) => {
          const t = setTimeout(res, 2500);
          finalWait = () => { clearTimeout(t); finalWait = null; res(); };
          ws.send(JSON.stringify({ t: 'commit' }));
        });
        try { ws.send(JSON.stringify({ t: 'end' })); ws.close(); } catch {}
      }
      ws = null; setState('idle');
    },
  };
}
