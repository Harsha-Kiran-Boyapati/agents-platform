# memstore

Agent memory as a service, part of agents-platform. Each platform owner has flat memory stores;
a store holds small text memories addressed by path; every write is versioned. The HTTP API mirrors
Anthropic's Managed Agents memory stores, so Anthropic's SDKs can talk to it unchanged. It has no keys
of its own: the platform's admin token, invite keys and Google logins work here too. See [API.md](API.md).

Stack: Node 22 (runs TypeScript directly, no build step), Fastify 5, PostgreSQL 16 via `pg`.

## In agents-platform

This directory is the `memstore` service in the repo's `docker-compose.yml`. Caddy strips the
`/memstore` prefix, so on the showcase host the base URL is `https://agents.harshakiran.com/memstore`.
It keeps its data in its own `memstore` database on the shared Postgres server, created on first
boot, and reads the platform's `api_keys` and `logins` tables to check credentials. It needs no
secrets beyond the platform's own `PLATFORM_API_TOKEN`.

## Run it alone

```bash
npm install
export DATABASE_URL=postgres://user:pass@localhost:5432/memstore            # created if missing
export PLATFORM_DATABASE_URL=postgres://user:pass@localhost:5432/platform   # the platform's database
export PLATFORM_API_TOKEN=...                                               # the platform's admin token
npm start                                                                   # applies migrations, listens on :8080
```

## Use it

```bash
curl -s -X POST localhost:8080/v1/memory_stores -H "x-api-key: $PLATFORM_KEY" \
  -H 'content-type: application/json' -d '{"name":"coach"}'
curl -s -X POST "localhost:8080/v1/memory_stores/$STORE/memories" -H "x-api-key: $PLATFORM_KEY" \
  -H 'content-type: application/json' -d '{"path":"/users/u1/summary.md","content":"..."}'
```

With Anthropic's SDK:

```ts
import Anthropic from '@anthropic-ai/sdk';
const ms = new Anthropic({ apiKey: process.env.PLATFORM_KEY, baseURL: 'https://agents.harshakiran.com/memstore' });
const store = await ms.beta.memoryStores.create({ name: 'coach' });
await ms.beta.memoryStores.memories.create(store.id, { path: '/users/u1/summary.md', content: '...' });
```

Hand an agent a short-lived key for one store:

```bash
curl -s -X POST "localhost:8080/v1/memory_stores/$STORE/tokens" -H "x-api-key: $PLATFORM_KEY" \
  -H 'content-type: application/json' -d '{"access":"read_write","expires_in":900}'
```

## Test

Tests run against a real Postgres. Each test file creates and drops two databases (the memory
store's, and a stand-in for the platform's with its key tables), so the user in `TEST_DATABASE_URL`
needs `CREATEDB`.

```bash
export TEST_DATABASE_URL=postgres://memstore:memstore@localhost:5432/postgres
npm test          # 17 tests, including one that drives the service with Anthropic's TypeScript SDK
npm run typecheck
```

## Layout

- `src/app.ts` routes · `src/memories.ts` write path (locking, versions, pruning) · `src/auth.ts` platform keys and scoped tokens
- `src/paths.ts` path rules · `src/serialize.ts` response shapes · `migrations/*.sql` schema
