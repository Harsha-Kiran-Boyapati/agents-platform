// A fake coach for local testing (COACH_MOCK=1). Same shape as the Aramb-backed one.
const replies = [
  "That sounds like a real signal. What part of the work used to feel exciting?",
  "Got it. If you had more scope, what would you want to own first?",
  "That's a clear next step. When this week will you ask?",
];
async function* streamText(text) {
  for (const word of text.split(/(\s+)/)) {
    await new Promise((r) => setTimeout(r, 15));
    yield { delta: word };
  }
}
export default {
  async open(_uid, name, context) {
    return { session: { i: 0 }, greeting: context ? `Hi ${name || 'there'}! Good to see you. How did this week go?` : '' };
  },
  stream(session, _text) {
    const r = replies[session.i++ % replies.length];
    return streamText(r);
  },
  async run(_session, text) {
    if (text.startsWith('[App: the person just ended')) {
      return JSON.stringify({
        talked: 'You feel stuck and want more scope where you are.',
        decided: 'Grow in your current team before looking outside.',
        promised: 'Ask your manager to let you own the next migration.',
        summary: 'You want more scope. You will ask to own the next migration.',
        todos: [{ text: 'Ask your manager to own the next migration', due: 'Due Fri' }],
        about: 'Backend engineer, wants more scope in the current team.',
      });
    }
    return 'Hi! Great to meet you. What would make this week a good one at work?';
  },
  close() {},
};
