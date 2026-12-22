# memstore

Hosted memory for agents: orgs own flat memory stores, stores hold small text memories addressed by path,
every write is versioned. The HTTP API mirrors Anthropic's Managed Agents memory stores, so Anthropic's
SDKs can talk to it unchanged. See [API.md](API.md).

Stack: Node 22 (runs TypeScript directly, no build step), Fastify 5, PostgreSQL 16 via `pg`.

## Run it

```bash
npm install
export DATABASE_URL=postgres://user:pass@localhost:5432/memstore
export TOKEN_SECRET=$(openssl rand -hex 32)   # signs scoped tokens
export ADMIN_TOKEN=$(openssl rand -hex 24)    # guards /admin
npm start                                     # applies migrations, listens on :8080
```

Create an org and its first key (either way):

```bash
node scripts/create-org.ts "Aramb"
curl -s -X POST localhost:8080/admin/orgs -H "authorization: Bearer $ADMIN_TOKEN" \
  -H 'content-type: application/json' -d '{"name":"Aramb"}'
```

## Use it

```bash
curl -s -X POST localhost:8080/v1/memory_stores -H "x-api-key: $KEY" \
  -H 'content-type: application/json' -d '{"name":"coach"}'
curl -s -X POST "localhost:8080/v1/memory_stores/$STORE/memories" -H "x-api-key: $KEY" \
  -H 'content-type: application/json' -d '{"path":"/users/u1/summary.md","content":"..."}'
```

With Anthropic's SDK:

```ts
import Anthropic from '@anthropic-ai/sdk';
const ms = new Anthropic({ apiKey: process.env.MEMSTORE_KEY, baseURL: 'https://memstore.example.com' });
const store = await ms.beta.memoryStores.create({ name: 'coach' });
await ms.beta.memoryStores.memories.create(store.id, { path: '/users/u1/summary.md', content: '...' });
```

Hand an agent a short-lived key for one store:

```bash
curl -s -X POST "localhost:8080/v1/memory_stores/$STORE/tokens" -H "x-api-key: $KEY" \
  -H 'content-type: application/json' -d '{"access":"read_write","expires_in":900}'
```

## Test

Tests run against a real Postgres. Each test file creates and drops its own database, so the user in
`TEST_DATABASE_URL` needs `CREATEDB`.

```bash
export TEST_DATABASE_URL=postgres://memstore:memstore@localhost:5432/postgres
npm test          # 16 tests, including one that drives the service with Anthropic's TypeScript SDK
npm run typecheck
```

## In agents-platform

This directory is the `memstore` service in the repo's `docker-compose.yml`. Caddy strips the
`/memstore` prefix, so on the showcase host the base URL is `https://agents.harshakiran.com/memstore`
and the admin endpoints are under `/memstore/admin`. The service creates its own `memstore`
database on the shared Postgres server on first boot.

## Deploy

`Dockerfile` builds a slim image (`node src/server.ts`). It needs `DATABASE_URL`, `TOKEN_SECRET`, `ADMIN_TOKEN`;
`PORT` defaults to 8080. Migrations run on start and are safe to repeat.

## Layout

- `src/app.ts` routes · `src/memories.ts` write path (locking, versions, pruning) · `src/auth.ts` keys and scoped tokens
- `src/paths.ts` path rules · `src/serialize.ts` response shapes · `migrations/*.sql` schema
