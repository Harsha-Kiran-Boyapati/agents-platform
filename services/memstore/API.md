# Memory store API (v1)

Wire-compatible with Anthropic's Managed Agents memory store API (`/v1/memory_stores`, beta
`agent-memory-2026-07-22`), so Anthropic's SDKs work against it by changing `baseURL` and `apiKey`.
Anything marked **ext** is ours, not Anthropic's.

## Auth

The memory store has no keys of its own: it accepts the platform's. Send the credential as
`x-api-key: <key>` (what Anthropic's SDKs send), `Authorization: Bearer <key>`, or the platform UI's
`platform_token` cookie. `anthropic-version` / `anthropic-beta` headers are accepted and ignored.

- **Platform admin token** (`PLATFORM_API_TOKEN`): the admin. Reaches and lists every store.
- **Invite key** (`plat_…`) or **Google login** (`sess_…`): that person. They see only the stores they
  created; anyone else's store is a 404. A login for an address in `PLATFORM_ADMIN_EMAILS` is the admin.
- **Scoped token** (`mst_…`, **ext**): reaches one store, `read_only` or `read_write`, expires in at most 1 hour.
  Revoking the key that minted it kills it too, and rotating `PLATFORM_API_TOKEN` kills them all.

Keys are checked against the platform's own `api_keys` and `logins` tables on every request, so revoking
a key on the platform revokes it here at once.

## Objects

**memory_store** — `{type, id: "memstore_…", name, owner (ext: platform key id or "admin"), created_at, updated_at, archived_at, last_sequence (ext), memory_count (ext)}`.
No `description` or `metadata`: what a store is for is the customer's business.

**memory** — `{type, id: "mem_…", memory_store_id, path, content, content_sha256, content_size_bytes, memory_version_id, version (ext), created_at, updated_at}`.
The ID is stable; renaming changes `path` only.

**memory_version** — `{type, id: "memver_…", memory_id, memory_store_id, operation: created|modified|deleted, path, content, content_sha256, content_size_bytes, created_by: {type:"api_actor", api_key_id}, created_at, redacted_at, redacted_by, version (ext), sequence (ext)}`.

**memory_prefix** — `{type, path: "/dir/"}`, returned by `depth=1` listings in place of deeper memories.

Errors: `{"type":"error","error":{"type":"…","message":"…"},"request_id":"req_…"}` with Anthropic's types:
`invalid_request_error` 400, `authentication_error` 401, `permission_error` 403, `not_found_error` 404,
`conflict_error` 409 (archived store, redacting a head version), `memory_path_conflict_error` 409 (adds
`conflicting_memory_id`, `conflicting_path`), `memory_precondition_failed_error` 409 (adds `current_version`,
`current_content_sha256` — ext), `request_too_large` 413.

Lists return `{data: [...], next_page: string|null}`; pass `next_page` back as `page`. `limit` 1–100, default 20, max 20 with `view=full`.

## Endpoints

| Method | Path | Notes |
|---|---|---|
| POST | `/v1/memory_stores` | `{name}` (1–255 chars). Owned by the caller. Not with a scoped token. |
| GET | `/v1/memory_stores` | Yours (all, for the admin). `include_archived`, `created_at[gte]`, `created_at[lte]`, `limit`, `page`. Newest first. |
| GET | `/v1/memory_stores/{id}` | |
| POST | `/v1/memory_stores/{id}` | Update `{name}`. |
| POST | `/v1/memory_stores/{id}/archive` | One way. Archived: no creates/updates; reads, deletes, redaction still work. |
| DELETE | `/v1/memory_stores/{id}` | Deletes memories and versions too. → `{type:"memory_store_deleted", id}` |
| POST | `/v1/memory_stores/{id}/tokens` | **ext** `{access: "read_only"\|"read_write", expires_in: seconds (default 900)}` → `{type:"memory_store_token", token, memory_store_id, access, expires_at}` |
| POST | `/v1/memory_stores/{id}/memories` | `{path, content}`. 409 `memory_path_conflict_error` if taken. `view` default `basic`. |
| GET | `/v1/memory_stores/{id}/memories` | `path_prefix` (must end in `/`), `depth` 0 (subtree) or 1 (children + `memory_prefix`), `view`, `limit`, `page`. Ordered by path. |
| GET | `/v1/memory_stores/{id}/memories/{mem}` | `view` default `full`. **ext** `version=N` reads an older kept version. |
| POST (or PATCH) | `/v1/memory_stores/{id}/memories/{mem}` | `{content?, path?, precondition?}`. Precondition `{type:"content_sha256", content_sha256}` or **ext** `{type:"version", version:N}`. Omit to write unconditionally. A write that changes nothing makes no version. |
| DELETE | `/v1/memory_stores/{id}/memories/{mem}` | `expected_content_sha256` or **ext** `expected_version`. → `{type:"memory_deleted", id}` |
| GET | `/v1/memory_stores/{id}/memory_versions` | Newest first. `memory_id`, `operation`, `api_key_id`, `created_at[gte\|lte]`, `view`, `limit`, `page`. **ext** `order=asc`, `sequence[gt]=N`. |
| GET | `/v1/memory_stores/{id}/memory_versions/{ver}` | `view` default `full`. |
| POST | `/v1/memory_stores/{id}/memory_versions/{ver}/redact` | Clears content, hash, size, path; keeps actor and times. Not allowed on a live memory's head. |

## Paths

Anthropic's rules — start with `/`, 1–20 segments, ≤ 1024 bytes, no empty, `.` or `..` segments — plus a strict
charset: lowercase letters, digits, `_`, `.`, `-`. Case-sensitive.

## Limits (env vars)

| Setting | Default | Anthropic |
|---|---|---|
| `MAX_MEMORY_BYTES` | 262144 (256 KiB) | 100 kB |
| `MAX_MEMORIES_PER_STORE` | 10000 | 10,000 |
| `KEEP_VERSIONS` per memory | 3 | 30 days, recent ones always kept |
| `MAX_TOKEN_TTL_SECONDS` | 3600 | — |

## Changes since N (ext)

Every write in a store takes the next `sequence` (gapless, per store); the store's `last_sequence` is the newest.
To sync: remember a sequence, then call
`GET /v1/memory_stores/{id}/memory_versions?order=asc&sequence[gt]=N`. Older versions of a memory may have been
pruned, but its newest change is always there.

Not in v1: atomic multi-memory writes, the agent-side filesystem mount, session/user actors.
