// The agent: writes down what the person meant, from what speech-to-text heard. On by default
// (LOGIT_AI=0 turns it off, and then the transcript is kept as it came). Through OpenRouter,
// with the key the platform already has (the same wire the platform's harness uses).
//
// It is passive: it never replies or chats. Its only output is the entry's text and, rarely,
// one short clarifying question when an ambiguity would change what gets recorded.

const URL = 'https://openrouter.ai/api/v1/chat/completions';

export const UNDERSTAND_PROMPT = `You keep a person's spoken log, like a captain's log. You never reply to them or chat.
For each entry you get what speech-to-text heard. Write down what they meant.

Rules for "text":
- Keep their words, their order and their voice. Never summarise, add, explain or polish.
- Remove fillers (um, uh, like, you know), stutters, false starts and words said twice by accident.
- When they correct themselves ("Tuesday, no wait, Wednesday", "scratch that"), keep only what they settled on.
- Fix words speech-to-text clearly misheard, using the earlier entries for names and terms they use.
- Add punctuation, capitals and paragraph breaks. Write numbers the way the person would write them.
- Mixed languages stay mixed. Do not translate.

Rules for "question" (almost always null):
- Ask only when one thing is ambiguous, the earlier entries don't settle it, and the answer would
  change what gets written down: an unclear "him" or "her" when two people fit, "next Tuesday"
  when it could be two dates, a number that was garbled.
- At most one short question, with up to 3 short likely answers in "choices".
- Never ask about feelings, never offer help, never ask to confirm something already clear.

Reply with only a JSON object: {"text": "...", "question": null} or
{"text": "...", "question": "Who is \\"him\\", Ravi or Arjun?", "choices": ["Ravi", "Arjun"]}`;

export const ANSWER_PROMPT = `You keep a person's spoken log. You asked them one clarifying question about an entry and
they answered. Rewrite the entry with the answer folded in, changing only what the answer settles
(for example "him" becomes "Ravi"). Keep everything else word for word.
Reply with only a JSON object: {"text": "..."}`;

function parseJson(raw) {
  const m = String(raw || '').match(/\{[\s\S]*\}/);
  if (!m) return null;
  try { return JSON.parse(m[0]); } catch { return null; }
}

export function openRouterAI({ key, model, fetch: f = fetch, maxPerDay = 500, timeoutMs = 20_000 }) {
  const used = new Map(); // owner -> { day, count }
  function allow(owner) {
    const day = new Date().toISOString().slice(0, 10);
    const u = used.get(owner);
    if (!u || u.day !== day) { used.set(owner, { day, count: 1 }); return true; }
    if (u.count >= maxPerDay) return false;
    u.count++; return true;
  }
  async function chat(owner, system, user, maxTokens) {
    if (!allow(owner)) throw Object.assign(new Error('daily AI limit reached'), { code: 'ai_limit' });
    const r = await f(URL, {
      method: 'POST',
      signal: AbortSignal.timeout(timeoutMs),
      headers: { 'content-type': 'application/json', authorization: `Bearer ${key}`, 'x-title': 'Log It' },
      body: JSON.stringify({ model, temperature: 0, max_tokens: maxTokens, messages: [{ role: 'system', content: system }, { role: 'user', content: user }] }),
    });
    if (!r.ok) throw Object.assign(new Error(`openrouter ${r.status}`), { code: 'ai_unavailable' });
    const j = parseJson((await r.json()).choices?.[0]?.message?.content);
    if (!j || typeof j.text !== 'string' || !j.text.trim()) throw Object.assign(new Error('bad reply'), { code: 'ai_unavailable' });
    return j;
  }
  const context = (earlier) => earlier.length
    ? 'Earlier entries, for names and terms (already written; do not rewrite these):\n' + earlier.map((e) => `#${e.n}: ${e.text}`).join('\n') + '\n\n'
    : '';

  return {
    model,
    // heard: what speech-to-text heard. Returns { text, question, choices }.
    async understand(owner, heard, earlier, { ask = true } = {}) {
      const j = await chat(owner, UNDERSTAND_PROMPT, `${context(earlier)}Heard:\n${heard}`, Math.min(4000, Math.ceil(heard.length / 2) + 300));
      const text = j.text.trim();
      // far longer than what was said is the model writing, not listening: keep the transcript
      if (text.length > heard.length * 1.5 + 40) throw Object.assign(new Error('understood text grew'), { code: 'ai_rejected' });
      const question = ask && typeof j.question === 'string' && j.question.trim() ? j.question.trim().slice(0, 200) : null;
      const choices = question && Array.isArray(j.choices) ? j.choices.map(String).map((s) => s.slice(0, 40)).filter(Boolean).slice(0, 3) : [];
      return { text, question, choices };
    },
    async answer(owner, entryText, question, answer) {
      const j = await chat(owner, ANSWER_PROMPT, `Entry:\n${entryText}\n\nYour question: ${question}\nTheir answer: ${answer}`, Math.min(4000, Math.ceil(entryText.length / 2) + 300));
      return j.text.trim();
    },
  };
}

// For local runs and tests: no model. Strips fillers, adds a capital and a stop; asks about a
// lone "him".
export function fakeAI() {
  const tidy = (t) => {
    t = t.replace(/\b(um+|uh+|you know)\b[,]?\s*/gi, '').replace(/\s+/g, ' ').trim();
    t = t.charAt(0).toUpperCase() + t.slice(1);
    return /[.!?]$/.test(t) ? t : t + '.';
  };
  return {
    model: 'fake',
    async understand(_o, heard, _e, { ask = true } = {}) {
      const text = tidy(heard);
      const q = ask && /\bhim\b/i.test(text) ? { question: 'Who is "him"?', choices: ['Ravi', 'Arjun'] } : { question: null, choices: [] };
      return { text, ...q };
    },
    async answer(_o, entryText, _q, answer) { return entryText.replace(/\bhim\b/i, answer); },
  };
}
