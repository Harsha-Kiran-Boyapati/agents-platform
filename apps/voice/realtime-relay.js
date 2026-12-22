// realtime-relay.js: server half of a live voice conversation, through OpenRouter's realtime
// API (alpha), e.g. Gemini Live. The browser (live.js) streams mic audio to this relay over
// our own WebSocket; the relay holds the OpenRouter key, opens the upstream session, sets the
// instructions and tools, runs tool calls on the server, and streams the voice back.
// Shared by apps: the career coach now, the voice logger next.
//
//   import { attachRealtime } from '../voice/realtime-relay.js';
//   import * as ws from 'ws';
//   attachRealtime(httpServer, { ws,
//     path: '/coach/api/live', key: process.env.OPENROUTER_API_KEY, model: 'google/gemini-3.8-live',
//     async open(url) {           // called per browser connection; throw to refuse it
//       return { instructions, tools, kickoff, onTool(name, args), onEnd({ said, ended }) };
//     },
//   });
//
// Browser <-> relay messages (JSON):
//   up:   {t:'audio', d:<base64 PCM16 24 kHz mono>}  {t:'text', text}  {t:'end'}
//   down: {t:'ready'} {t:'audio', d} {t:'say', d:<caption delta>} {t:'said', text}
//         {t:'interrupt'} {t:'heard', text} {t:'tool', name, args} {t:'result', data}
//         {t:'error', code, message} {t:'closed', reason}
//
// Upstream protocol: OpenRouter's realtime alpha speaks the OpenAI Realtime GA schema.
// Unknown event types are ignored, as OpenRouter asks.
// `ws` is passed in by the app (import * as ws from 'ws'), so this shared file has no
// dependencies of its own to resolve.

const UPSTREAM = process.env.OPENROUTER_REALTIME_URL || 'wss://openrouter.ai/api/alpha/realtime';

export function attachRealtime(server, { ws: wsLib, path, key, model, voice = null, provider = null, log = console, open }) {
  const { WebSocketServer, WebSocket } = wsLib;
  const wss = new WebSocketServer({ noServer: true, maxPayload: 1 << 20 });
  server.on('upgrade', (req, socket, head) => {
    const url = new URL(req.url, 'http://x');
    if (url.pathname !== path) return;
    wss.handleUpgrade(req, socket, head, (client) => run(client, url).catch((err) => {
      log.error('realtime', err.message);
      send(client, { t: 'error', code: err.code || 'refused', message: err.message });
      client.close(1011);
    }));
  });

  function send(ws, msg) { if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg)); }

  async function run(client, url) {
    const s = await open(url);
    const q = new URLSearchParams({ model, ...(provider ? { provider: JSON.stringify(provider) } : {}) });
    const up = new WebSocket(`${UPSTREAM}?${q}`, { headers: { Authorization: `Bearer ${key}` } });
    let ending = false, finished = false;
    let said = [];               // what the model said, turn by turn (captions)
    let current = '';
    const calls = new Map();     // call_id -> {name, args}, waiting for response.done
    const cancelled = new Set();
    let endTimer = null;
    const waiters = new Map();   // tool name -> resolve

    const upSend = (ev) => { if (up.readyState === WebSocket.OPEN) up.send(JSON.stringify(ev)); };
    const userText = (text) => {
      upSend({ type: 'conversation.item.create', item: { type: 'message', role: 'user', content: [{ type: 'input_text', text }] } });
      upSend({ type: 'response.create' });
    };

    up.on('unexpected-response', (_req, res) => {
      const code = { 402: 'no_balance', 403: 'no_access', 429: 'busy', 400: 'bad_request' }[res.statusCode] || 'upstream_failed';
      send(client, { t: 'error', code, message: `realtime ${res.statusCode}` });
      client.close(1011);
    });
    up.on('error', (err) => { log.error('realtime upstream', err.message); });

    up.on('open', () => {
      upSend({
        type: 'session.update',
        session: {
          type: 'realtime',
          instructions: s.instructions,
          output_modalities: ['audio'],
          audio: {
            input: { format: { type: 'audio/pcm', rate: 24000 }, turn_detection: { type: 'server_vad' } },
            output: { format: { type: 'audio/pcm', rate: 24000 }, ...(voice ? { voice } : {}) },
          },
          tools: s.tools || [],
          tool_choice: 'auto',
        },
      });
      if (s.kickoff) userText(s.kickoff);
      send(client, { t: 'ready' });
    });

    async function runTool(callId, name, argsJson) {
      if (cancelled.has(callId)) return;
      let args = {};
      try { args = argsJson ? JSON.parse(argsJson) : {}; } catch {}
      let result;
      try { result = (await s.onTool?.(name, args)) ?? { ok: true }; }
      catch (err) { result = { ok: false, error: String(err.message || err) }; }
      send(client, { t: 'tool', name, args });
      waiters.get(name)?.(args); waiters.delete(name);
      if (ending) return; // the call is over: no more replies
      upSend({ type: 'conversation.item.create', item: { type: 'function_call_output', call_id: callId, output: JSON.stringify(result) } });
      // Gemini Live carries on by itself after a tool result; other models need a nudge.
      if (!/gemini/i.test(model)) upSend({ type: 'response.create' });
    }

    up.on('message', (raw) => {
      let ev; try { ev = JSON.parse(raw.toString()); } catch { return; }
      switch (ev.type) {
        case 'response.output_audio.delta':
        case 'response.audio.delta':
          if (!ending && ev.delta) send(client, { t: 'audio', d: ev.delta });
          break;
        case 'response.output_audio_transcript.delta':
        case 'response.audio_transcript.delta':
          if (ev.delta) { current += ev.delta; if (!ending) send(client, { t: 'say', d: ev.delta }); }
          break;
        case 'response.output_audio_transcript.done':
        case 'response.audio_transcript.done': {
          const text = (ev.transcript || current).trim();
          if (text) { said.push(text); send(client, { t: 'said', text }); }
          current = '';
          break;
        }
        case 'input_audio_buffer.speech_started':
          send(client, { t: 'interrupt' });
          break;
        case 'conversation.item.input_audio_transcription.completed':
          if (ev.transcript) send(client, { t: 'heard', text: ev.transcript });
          break;
        case 'response.function_call_arguments.done':
          calls.set(ev.call_id, { name: ev.name, args: ev.arguments, response: ev.response_id });
          break;
        case 'response.done': {
          if (current.trim()) { said.push(current.trim()); send(client, { t: 'said', text: current.trim() }); current = ''; }
          const status = ev.response?.status;
          // function calls can also arrive only as output items of the finished response
          for (const item of ev.response?.output || []) {
            if (item.type === 'function_call' && !calls.has(item.call_id)) calls.set(item.call_id, { name: item.name, args: item.arguments });
          }
          if (status && status !== 'completed') { calls.clear(); break; }
          for (const [id, c] of calls) runTool(id, c.name, c.args);
          calls.clear();
          break;
        }
        case 'openrouter.tool_call.cancelled':
          for (const id of ev.call_ids || []) { cancelled.add(id); calls.delete(id); }
          break;
        case 'error':
          log.error('realtime error', ev.error?.code, ev.error?.message);
          send(client, { t: 'error', code: ev.error?.code || 'upstream_error', message: ev.error?.message || '' });
          break;
        default: break; // keepalives and events we don't use
      }
    });

    async function finish(reason) {
      if (finished) return;
      finished = true;
      clearTimeout(endTimer);
      try { up.close(1000); } catch {}
      let data = null;
      try { data = await s.onEnd?.({ said, reason }); } catch (err) { log.error('realtime onEnd', err.message); }
      send(client, { t: 'result', data });
      send(client, { t: 'closed', reason });
      try { client.close(1000); } catch {}
    }

    up.on('close', (code, reason) => { if (!finished) finish(reason?.toString() || `upstream closed ${code}`); });

    client.on('message', async (raw) => {
      let m; try { m = JSON.parse(raw.toString()); } catch { return; }
      if (m.t === 'audio' && !ending && typeof m.d === 'string') upSend({ type: 'input_audio_buffer.append', audio: m.d });
      else if (m.t === 'text' && !ending && m.text) userText(String(m.text).slice(0, 2000));
      else if (m.t === 'end' && !ending) {
        ending = true;
        // ask for the closing note as a tool call, then hang up (or give up after a while)
        if (s.endPrompt && up.readyState === WebSocket.OPEN) {
          const got = new Promise((res) => waiters.set(s.endTool, res));
          userText(s.endPrompt);
          endTimer = setTimeout(() => finish('ended'), 12000);
          await got; finish('ended');
        } else finish('ended');
      }
    });
    client.on('close', () => { ending = true; if (!finished) finish('browser closed'); });
  }
  return wss;
}
