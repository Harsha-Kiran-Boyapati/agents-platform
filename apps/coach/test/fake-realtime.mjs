// A stand-in for OpenRouter's realtime API (OpenAI Realtime GA events), enough for the coach.
import { WebSocketServer } from 'ws';
const wss = new WebSocketServer({ port: Number(process.env.FAKE_RT_PORT || 8098) });
wss.on('connection', (ws, req) => {
  const auth = req.headers.authorization;
  const send = (e) => ws.send(JSON.stringify(e));
  let n = 0, session = null, audioBytes = 0;
  const reply = (text, toolCall) => {
    const id = `resp_${++n}`;
    send({ type: 'response.created', response: { id } });
    if (text) {
      send({ type: 'response.output_audio.delta', response_id: id, delta: Buffer.alloc(4800).toString('base64') });
      for (const w of text.split(' ')) send({ type: 'response.output_audio_transcript.delta', response_id: id, delta: w + ' ' });
      send({ type: 'response.output_audio_transcript.done', response_id: id, transcript: text });
    }
    if (toolCall) send({ type: 'response.function_call_arguments.done', response_id: id, call_id: `call_${n}`, name: toolCall.name, arguments: JSON.stringify(toolCall.args) });
    send({ type: 'response.done', response: { id, status: 'completed' } });
  };
  ws.on('message', (raw) => {
    const e = JSON.parse(raw);
    if (e.type === 'session.update') { session = e.session; send({ type: 'session.updated', session, _auth: auth }); }
    if (e.type === 'input_audio_buffer.append') {
      audioBytes += Buffer.from(e.audio, 'base64').length;
      if (audioBytes >= 9600 && audioBytes - Buffer.from(e.audio, 'base64').length < 9600) {
        send({ type: 'input_audio_buffer.speech_started' });
        setTimeout(() => reply("That's a clear step. I'll put it on your list.", { name: 'save_todo', args: { text: 'Ask to own the migration', due: 'Due Fri' } }), 50);
      }
    }
    if (e.type === 'conversation.item.create' && e.item.type === 'message') {
      const t = e.item.content[0].text;
      if (t.startsWith('[App: this is their very first')) setTimeout(() => reply("Hi, I'm your career coach. What should I call you?"), 30);
      else if (t.startsWith('[App: the person just ended')) setTimeout(() => reply('', { name: 'save_session_note', args: { talked: 'You want more scope.', summary: 'Wants scope; will ask to own the migration.', about: 'Riya, backend engineer, wants scope.', decided: 'Stay and grow.' } }), 30);
      else if (t === 'My name is Riya') setTimeout(() => reply('Nice to meet you, Riya.', { name: 'save_profile', args: { name: 'Riya', role: 'Backend engineer, 4 years' } }), 30);
      else setTimeout(() => reply('Tell me more.'), 30);
    }
    if (e.type === 'conversation.item.create' && e.item.type === 'function_call_output') send({ type: 'conversation.item.created', item: e.item });
  });
});
console.log('fake realtime up');
