// The log: one sequential stream per person, like a captain's log. No AI in here.
//
// The rules harsha chose (2026-12-22):
// - One entry per spoken turn: each time you speak and stop. One continuous stream: no sessions.
// - An entry holds what was understood, and only that. What speech-to-text heard is not kept.
// - The entry you are on is open: it can be changed in place, by voice or typing, no history.
// - It seals when the next entry starts, or after a short quiet spell (2 minutes by default).
//   A sealed entry changes only by a new version; the older versions are kept.
// - The memory layer reads sealed entries only ("entries since N").
//
// n counts 1, 2, 3... per person and is never reused. Delete is the only removal and leaves a gap.
// The database enforces the sealing rules itself (triggers), so no code path can forget them.
//
// Storage: the platform's Postgres, schema `logit`, so the platform's nightly backup covers it.
// Search is plain text in the database: every word must appear, any language, substrings match.
import pg from 'pg';

export const MAX_TEXT = 20_000;
export const SEAL_AFTER_MS = 2 * 60_000;

const SCHEMA = `
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS logit;

-- one row per person: the last number handed out. Moving it under this row's lock is what keeps
-- n gapless and in order, however many devices log at once.
CREATE TABLE IF NOT EXISTS logit.logs (
  owner       text PRIMARY KEY,
  head        bigint NOT NULL DEFAULT 0,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS logit.entries (
  owner      text   NOT NULL REFERENCES logit.logs(owner) ON DELETE CASCADE,
  n          bigint NOT NULL,
  at         timestamptz NOT NULL DEFAULT now(),
  source     text   NOT NULL CHECK (source IN ('voice', 'typed')),
  text       text   NOT NULL CHECK (length(text) BETWEEN 1 AND ${MAX_TEXT}),
  -- who wrote the current text: the agent (understood from speech), the person (typed or
  -- corrected it), or speech (the agent was off or failed, so it is the transcript as it came)
  text_by    text   NOT NULL CHECK (text_by IN ('agent', 'person', 'speech')),
  rev        int    NOT NULL DEFAULT 1,
  touched_at timestamptz NOT NULL DEFAULT now(),
  sealed_at  timestamptz,
  PRIMARY KEY (owner, n)
);
CREATE INDEX IF NOT EXISTS entries_text_trgm ON logit.entries USING gin (text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS entries_open      ON logit.entries (owner) WHERE sealed_at IS NULL;

-- earlier versions of a sealed entry; written once, never changed
CREATE TABLE IF NOT EXISTS logit.revisions (
  owner   text   NOT NULL,
  n       bigint NOT NULL,
  rev     int    NOT NULL,
  text    text   NOT NULL,
  text_by text   NOT NULL,
  at      timestamptz NOT NULL,
  PRIMARY KEY (owner, n, rev),
  FOREIGN KEY (owner, n) REFERENCES logit.entries(owner, n) ON DELETE CASCADE
);

-- clarifying questions the agent chose to ask about an entry (the optional layer on top)
CREATE TABLE IF NOT EXISTS logit.questions (
  owner      text   NOT NULL,
  n          bigint NOT NULL,
  question   text   NOT NULL,
  choices    jsonb  NOT NULL DEFAULT '[]',
  asked_at   timestamptz NOT NULL DEFAULT now(),
  closed_at  timestamptz,
  outcome    text CHECK (outcome IN ('answered', 'skipped')),
  PRIMARY KEY (owner, n),
  FOREIGN KEY (owner, n) REFERENCES logit.entries(owner, n) ON DELETE CASCADE
);

-- The sealing rules, where they cannot be forgotten.
CREATE OR REPLACE FUNCTION logit.guard_entry() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.owner <> OLD.owner OR NEW.n <> OLD.n THEN RAISE EXCEPTION 'an entry cannot move'; END IF;
  IF OLD.sealed_at IS NULL THEN RETURN NEW; END IF;           -- open: change freely
  IF NEW.at <> OLD.at OR NEW.source <> OLD.source OR NEW.sealed_at IS DISTINCT FROM OLD.sealed_at THEN
    RAISE EXCEPTION 'entry % is sealed', OLD.n;
  END IF;
  IF NEW.rev <> OLD.rev + 1 OR NOT EXISTS (
       SELECT 1 FROM logit.revisions r WHERE r.owner = OLD.owner AND r.n = OLD.n AND r.rev = OLD.rev) THEN
    RAISE EXCEPTION 'entry % is sealed: a fix must be a new version', OLD.n;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS entries_guard ON logit.entries;
CREATE TRIGGER entries_guard BEFORE UPDATE ON logit.entries
  FOR EACH ROW EXECUTE FUNCTION logit.guard_entry();

CREATE OR REPLACE FUNCTION logit.no_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'versions are written once'; END $$;
DROP TRIGGER IF EXISTS revisions_no_update ON logit.revisions;
CREATE TRIGGER revisions_no_update BEFORE UPDATE ON logit.revisions
  FOR EACH ROW EXECUTE FUNCTION logit.no_rewrite();
`;

const ms = (t) => (t ? new Date(t).getTime() : null);
const entryOut = (r) => ({
  n: Number(r.n), at: ms(r.at), source: r.source, text: r.text, text_by: r.text_by,
  rev: r.rev, sealed: !!r.sealed_at, sealed_at: ms(r.sealed_at),
  ...(r.question ? { question: { text: r.question, choices: r.choices || [] } } : {}),
});
const likeEscape = (s) => s.replace(/[\\%_]/g, (c) => '\\' + c);
const fail = (status, code, message) => Object.assign(new Error(message), { status, code });

// entries joined with their open clarifying question, if any
const SELECT = `SELECT e.*, q.question, q.choices FROM logit.entries e
  LEFT JOIN logit.questions q ON q.owner = e.owner AND q.n = e.n AND q.closed_at IS NULL`;

export async function pgLog(connectionString, { log = console, sealAfterMs = SEAL_AFTER_MS, now = () => Date.now() } = {}) {
  const pool = new pg.Pool({ connectionString, max: 5 });
  pool.on('error', (err) => log.error('postgres', err.message));
  await pool.query(SCHEMA);
  const ts = () => new Date(now());

  async function tx(fn) {
    const c = await pool.connect();
    try {
      await c.query('BEGIN');
      const out = await fn(c);
      await c.query('COMMIT');
      return out;
    } catch (err) {
      await c.query('ROLLBACK').catch(() => {});
      throw err;
    } finally { c.release(); }
  }

  // Lock this person's log row (creating it the first time), then seal an open entry that has
  // gone quiet. Everything that changes a person's log runs after this, one at a time.
  async function lock(c, owner) {
    await c.query('INSERT INTO logit.logs (owner) VALUES ($1) ON CONFLICT DO NOTHING', [owner]);
    const { rows: [l] } = await c.query('SELECT * FROM logit.logs WHERE owner = $1 FOR UPDATE', [owner]);
    await c.query(
      `UPDATE logit.entries SET sealed_at = touched_at + $3 * interval '1 millisecond'
       WHERE owner = $1 AND sealed_at IS NULL AND touched_at < $2`,
      [owner, new Date(now() - sealAfterMs), sealAfterMs]);
    return l;
  }
  const settled = (fn) => async (owner, ...args) => {
    await tx((c) => lock(c, owner)); // a quiet entry reads as sealed
    return fn(owner, ...args);
  };
  async function one(q, owner, n) {
    const { rows: [e] } = await q.query(`${SELECT} WHERE e.owner = $1 AND e.n = $2`, [owner, n]);
    return e || null;
  }

  return {
    kind: 'postgres',
    pool,
    close: () => pool.end(),

    // ---------------------------------------------------------------- add
    // A new entry seals the one before it.
    append: (owner, { text, source, by }) => tx(async (c) => {
      const l = await lock(c, owner);
      await c.query('UPDATE logit.entries SET sealed_at = $2 WHERE owner = $1 AND sealed_at IS NULL', [owner, ts()]);
      const n = Number(l.head) + 1;
      await c.query('UPDATE logit.logs SET head = $2 WHERE owner = $1', [owner, n]);
      await c.query(
        `INSERT INTO logit.entries (owner, n, at, touched_at, source, text, text_by)
         VALUES ($1, $2, $3, $3, $4, $5, $6)`, [owner, n, ts(), source, text, by]);
      return entryOut(await one(c, owner, n));
    }),

    // ---------------------------------------------------------------- amend
    // Open entry: replaced in place. Sealed entry: a new version; the old one is kept.
    // `expect` (optional) is the text the caller last saw: if it changed meanwhile, nothing is
    // written and the call fails with 409 changed, so an agent never overwrites a person's edit.
    amend: (owner, n, { text, by, expect = null }) => tx(async (c) => {
      await lock(c, owner);
      const e = await one(c, owner, n);
      if (!e) throw fail(404, 'not_found', `entry ${n} not found`);
      if (expect != null && expect !== e.text) throw fail(409, 'changed', `entry ${n} changed meanwhile`);
      if (text === e.text) return entryOut(e);
      if (!e.sealed_at) {
        await c.query('UPDATE logit.entries SET text = $3, text_by = $4, touched_at = $5 WHERE owner = $1 AND n = $2',
          [owner, n, text, by, ts()]);
      } else {
        await c.query('INSERT INTO logit.revisions (owner, n, rev, text, text_by, at) VALUES ($1, $2, $3, $4, $5, $6)',
          [owner, n, e.rev, e.text, e.text_by, e.touched_at]);
        await c.query('UPDATE logit.entries SET text = $3, text_by = $4, rev = rev + 1, touched_at = $5 WHERE owner = $1 AND n = $2',
          [owner, n, text, by, ts()]);
      }
      return entryOut(await one(c, owner, n));
    }),

    // seal the open entry now (the app's "Seal" button)
    seal: (owner) => tx(async (c) => {
      await lock(c, owner);
      const { rows } = await c.query(
        'UPDATE logit.entries SET sealed_at = $2 WHERE owner = $1 AND sealed_at IS NULL RETURNING n', [owner, ts()]);
      return rows.map((r) => Number(r.n));
    }),

    // ---------------------------------------------------------------- read
    // newest `limit` entries below `before` (or the newest overall), oldest first
    page: settled(async (owner, { before = null, limit = 50 } = {}) => {
      const { rows } = await pool.query(
        `${SELECT} WHERE e.owner = $1 AND ($2::bigint IS NULL OR e.n < $2) ORDER BY e.n DESC LIMIT $3`,
        [owner, before, limit + 1]);
      const { rows: [h] } = await pool.query('SELECT head FROM logit.logs WHERE owner = $1', [owner]);
      const { rows: [cnt] } = await pool.query('SELECT count(*)::int AS c FROM logit.entries WHERE owner = $1', [owner]);
      return { entries: rows.slice(0, limit).reverse().map(entryOut), more: rows.length > limit, head: Number(h?.head || 0), count: cnt.c };
    }),

    // a window around entry n, for jumping from a search hit into the log
    around: settled(async (owner, n, span = 20) => {
      const { rows } = await pool.query(`${SELECT} WHERE e.owner = $1 AND e.n BETWEEN $2 AND $3 ORDER BY e.n`, [owner, n - span, n + span]);
      return rows.map(entryOut);
    }),

    // one entry with its earlier versions, oldest first
    get: settled(async (owner, n) => {
      const e = await one(pool, owner, n);
      if (!e) return null;
      const { rows } = await pool.query('SELECT * FROM logit.revisions WHERE owner = $1 AND n = $2 ORDER BY rev', [owner, n]);
      return { ...entryOut(e), versions: rows.map((r) => ({ rev: r.rev, text: r.text, text_by: r.text_by, at: ms(r.at) })) };
    }),

    search: settled(async (owner, q, { limit = 100, before = null } = {}) => {
      const words = String(q).trim().split(/\s+/).filter(Boolean).slice(0, 8);
      if (!words.length) return { entries: [], more: false };
      const conds = words.map((_, i) => `e.text ILIKE $${i + 4}`).join(' AND ');
      const { rows } = await pool.query(
        `${SELECT} WHERE e.owner = $1 AND ($2::bigint IS NULL OR e.n < $2) AND ${conds} ORDER BY e.n DESC LIMIT $3`,
        [owner, before, limit + 1, ...words.map((w) => `%${likeEscape(w)}%`)]);
      return { entries: rows.slice(0, limit).map(entryOut), more: rows.length > limit };
    }),

    // for the memory layer: sealed entries after n = since, in order. A later version of an entry
    // is not sent again here; a reader that cares compares `rev`.
    since: settled(async (owner, since = 0, limit = 200) => {
      const { rows } = await pool.query(
        `${SELECT} WHERE e.owner = $1 AND e.n > $2 AND e.sealed_at IS NOT NULL ORDER BY e.n LIMIT $3`, [owner, since, limit]);
      return { entries: rows.map(entryOut), next: rows.length ? Number(rows[rows.length - 1].n) : since };
    }),

    async *all(owner) {
      for (let after = 0; ;) {
        const { rows } = await pool.query(`${SELECT} WHERE e.owner = $1 AND e.n > $2 ORDER BY e.n LIMIT 1000`, [owner, after]);
        if (!rows.length) return;
        for (const r of rows) yield entryOut(r);
        after = Number(rows[rows.length - 1].n);
      }
    },

    async remove(owner, n) {
      const { rowCount } = await pool.query('DELETE FROM logit.entries WHERE owner = $1 AND n = $2', [owner, n]);
      return rowCount > 0;
    },

    // ---------------------------------------------------------------- clarifying questions
    questions: {
      async ask(owner, n, question, choices = []) {
        await pool.query(
          `INSERT INTO logit.questions (owner, n, question, choices) VALUES ($1, $2, $3, $4)
           ON CONFLICT (owner, n) DO NOTHING`, [owner, n, question, JSON.stringify(choices.slice(0, 4))]);
      },
      async open(owner, n) {
        const { rows: [q] } = await pool.query('SELECT * FROM logit.questions WHERE owner = $1 AND n = $2 AND closed_at IS NULL', [owner, n]);
        return q ? { text: q.question, choices: q.choices } : null;
      },
      async close(owner, n, outcome) {
        await pool.query('UPDATE logit.questions SET closed_at = now(), outcome = $3 WHERE owner = $1 AND n = $2 AND closed_at IS NULL', [owner, n, outcome]);
      },
      async askedToday(owner) {
        const { rows: [r] } = await pool.query(
          "SELECT count(*)::int AS c FROM logit.questions WHERE owner = $1 AND asked_at > now() - interval '1 day'", [owner]);
        return r.c;
      },
    },
  };
}
