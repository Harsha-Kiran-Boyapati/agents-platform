// Where the coach keeps each person's memory: name, onboarding answers, running summary,
// session notes and to-dos. One JSON document per person, behind one small interface:
//
//   get(uid) -> person | null        put(uid, person)
//
// Two backends:
//   file      (default) COACH_DATA_DIR/people/<uid>.json, on a Docker volume
//   memstore  MEMSTORE_URL + MEMSTORE_KEY + MEMSTORE_STORE_ID: the memory store service,
//             one memory per person at /coach/users/<uid>.json, every write versioned
import { mkdirSync, readFileSync, writeFileSync, renameSync, existsSync } from 'node:fs';
import { join } from 'node:path';

export function fileMemory(dir) {
  const people = join(dir, 'people');
  mkdirSync(people, { recursive: true });
  const file = (uid) => join(people, `${uid}.json`);
  return {
    kind: 'file',
    async get(uid) { return existsSync(file(uid)) ? JSON.parse(readFileSync(file(uid), 'utf8')) : null; },
    async put(uid, person) {
      const tmp = file(uid) + '.tmp';
      writeFileSync(tmp, JSON.stringify(person, null, 2));
      renameSync(tmp, file(uid));
    },
  };
}

export function memstoreMemory({ url, key, storeId }) {
  const base = `${url.replace(/\/$/, '')}/v1/memory_stores/${storeId}`;
  const headers = { 'content-type': 'application/json', 'x-api-key': key };
  const ids = new Map(); // uid -> memory id
  const path = (uid) => `/coach/users/${uid}.json`;
  async function find(uid) {
    if (ids.has(uid)) return ids.get(uid);
    const q = new URLSearchParams({ path_prefix: '/coach/users/', depth: '1', limit: '1000' });
    // a narrow lookup: list the folder and match the path (the store has no get-by-path)
    const r = await fetch(`${base}/memories?${q}`, { headers });
    if (!r.ok) throw new Error(`memstore list ${r.status}`);
    const hit = ((await r.json()).data || []).find((m) => m.path === path(uid));
    if (hit) ids.set(uid, hit.id);
    return hit?.id || null;
  }
  return {
    kind: 'memstore',
    async get(uid) {
      const id = await find(uid);
      if (!id) return null;
      const r = await fetch(`${base}/memories/${id}`, { headers });
      if (r.status === 404) { ids.delete(uid); return null; }
      if (!r.ok) throw new Error(`memstore get ${r.status}`);
      return JSON.parse((await r.json()).content);
    },
    async put(uid, person, retried = false) {
      const content = JSON.stringify(person);
      const id = await find(uid);
      if (id) {
        const r = await fetch(`${base}/memories/${id}`, { method: 'POST', headers, body: JSON.stringify({ content }) });
        if (r.ok) return;
        if (r.status !== 404) throw new Error(`memstore update ${r.status}`);
        ids.delete(uid);
      }
      const r = await fetch(`${base}/memories`, { method: 'POST', headers, body: JSON.stringify({ path: path(uid), content }) });
      if (r.status === 409 && !retried) { ids.delete(uid); return this.put(uid, person, true); }
      if (!r.ok) throw new Error(`memstore create ${r.status}`);
      ids.set(uid, (await r.json()).id);
    },
  };
}
