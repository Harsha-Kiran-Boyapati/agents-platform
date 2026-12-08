-- P1. Tables per docs/API.md. Idempotent.

CREATE TABLE IF NOT EXISTS agents (
    id              TEXT        PRIMARY KEY,
    name            TEXT        NOT NULL,
    current_version INTEGER     NOT NULL,
    archived_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agent_versions (
    agent_id    TEXT        NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    version     INTEGER     NOT NULL,
    model       JSONB       NOT NULL,
    system      TEXT,
    description TEXT,
    tools       JSONB       NOT NULL DEFAULT '[]',
    metadata    JSONB       NOT NULL DEFAULT '{}',
    permissions JSONB       NOT NULL DEFAULT '{}',  -- {tool|"*": auto|always_ask|always_deny}
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (agent_id, version)
);

CREATE TABLE IF NOT EXISTS sessions (
    id              TEXT        PRIMARY KEY,
    title           TEXT,
    agent_id        TEXT        NOT NULL REFERENCES agents(id),
    agent_version   INTEGER     NOT NULL,
    agent_overrides JSONB,
    agent_snapshot  JSONB       NOT NULL,
    fs_snapshot     TEXT,                                -- filesystem state, not a machine
    status          TEXT        NOT NULL,            -- idle|running|terminated
    usage           JSONB       NOT NULL DEFAULT '{}',
    budget          JSONB,                               -- {type, max_list_cost:{amount,currency}}
    metadata        JSONB       NOT NULL DEFAULT '{}',
    archived_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS session_threads (
    id               TEXT        PRIMARY KEY,
    session_id       TEXT        NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    parent_thread_id TEXT        REFERENCES session_threads(id),
    agent_name       TEXT        NOT NULL,
    agent_snapshot   JSONB       NOT NULL,
    status           TEXT        NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS threads_one_primary
    ON session_threads (session_id) WHERE parent_thread_id IS NULL;

-- processed_at is the order. NULL means the event never happened.
CREATE TABLE IF NOT EXISTS events (
    id           TEXT        PRIMARY KEY,
    session_id   TEXT        NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    thread_id    TEXT        REFERENCES session_threads(id),
    type         TEXT        NOT NULL,
    payload      JSONB       NOT NULL DEFAULT '{}',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at TIMESTAMPTZ,
    UNIQUE (session_id, processed_at)
);
CREATE INDEX IF NOT EXISTS events_session_idx ON events (session_id, processed_at);
CREATE INDEX IF NOT EXISTS events_type_idx    ON events (session_id, type);

-- The lease is gone: Temporal's workflow_id = thread_id is what makes a period
-- exclusive. Dropped here so an existing database converges with a fresh one.
ALTER TABLE sessions DROP COLUMN IF EXISTS lease_owner;
ALTER TABLE sessions DROP COLUMN IF EXISTS lease_expires;

-- Sessions predating the budget ceiling. NULL means unbounded, which is what
-- they were.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS budget JSONB;

-- Replay protection for POST /v1/sessions/{id}/events. A key is unique within
-- its session, and NULL means the caller sent none -- NULLs are distinct in a
-- Postgres unique index, so unkeyed sends are unaffected.
ALTER TABLE events ADD COLUMN IF NOT EXISTS request_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS events_request_key
    ON events (session_id, request_key) WHERE request_key IS NOT NULL;

-- The gate. Versions predating it permit everything, which is what they did.
ALTER TABLE agent_versions ADD COLUMN IF NOT EXISTS permissions JSONB NOT NULL DEFAULT '{}';

-- ADR-0012: a session owns filesystem state, not a container. Old values were
-- instance ids, which are not handles, so they are dropped rather than renamed.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS fs_snapshot TEXT;
ALTER TABLE sessions DROP COLUMN IF EXISTS sandbox_id;

-- ADR-0013: whose is it, and how much may they spend. One row per invited
-- person. Only a hash of the key is kept, so a database dump holds no
-- credentials. `spent_deleted_usd` is what the person's deleted sessions had
-- spent: without it, deleting a session would hand the spend back.
CREATE TABLE IF NOT EXISTS api_keys (
    id                TEXT        PRIMARY KEY,
    label             TEXT        NOT NULL,
    key_hash          TEXT        NOT NULL UNIQUE,
    spend_cap_cents   INTEGER     NOT NULL CHECK (spend_cap_cents >= 0),
    spent_deleted_usd NUMERIC     NOT NULL DEFAULT 0,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at        TIMESTAMPTZ
);

-- A person may be invited by email and signed in with Google (ADR-0014), so a key
-- need not have a secret: `key_hash` is NULL for one that is reached only through
-- Google. UNIQUE still holds -- NULLs do not collide. The email is unique among live
-- invites only, so revoking someone and inviting them again is possible.
ALTER TABLE api_keys ALTER COLUMN key_hash DROP NOT NULL;
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS email TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS api_keys_email_idx ON api_keys (lower(email))
    WHERE revoked_at IS NULL;

-- What a browser holds after Google sign-in. One person can be signed in on several
-- devices, so logins are rows of their own; the key they belong to stays the owner.
-- Only the hash is stored, as for a key. Deleting the key deletes its logins.
CREATE TABLE IF NOT EXISTS logins (
    token_hash TEXT        PRIMARY KEY,
    key_id     TEXT        NOT NULL REFERENCES api_keys(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS logins_key_idx ON logins (key_id);

-- The admin signs in with Google too (PLATFORM_ADMIN_EMAILS). The admin is not a row in
-- api_keys, so such a login names an address instead of a key. The address is checked
-- against the setting on every request, so taking someone off the list ends their login.
ALTER TABLE logins ALTER COLUMN key_id DROP NOT NULL;
ALTER TABLE logins ADD COLUMN IF NOT EXISTS admin_email TEXT;

-- 'admin' is the owner of everything created with the configured token, and of
-- everything that predates keys -- which is what the DEFAULT gives existing rows.
ALTER TABLE agents   ADD COLUMN IF NOT EXISTS owner TEXT NOT NULL DEFAULT 'admin';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS owner TEXT NOT NULL DEFAULT 'admin';
-- Everything is readable by anyone; an owner may hide an agent (and so its sessions)
-- from everyone but themselves and the admin.
ALTER TABLE agents ADD COLUMN IF NOT EXISTS visibility TEXT NOT NULL DEFAULT 'public';
CREATE INDEX IF NOT EXISTS agents_owner_idx   ON agents (owner);
CREATE INDEX IF NOT EXISTS sessions_owner_idx ON sessions (owner, created_at);

-- ADR-0015: the sandbox lifecycle is chosen per agent. '{}' means the `turn`
-- lifecycle, which is what every agent before this had.
ALTER TABLE agent_versions ADD COLUMN IF NOT EXISTS sandbox JSONB NOT NULL DEFAULT '{}';
-- The box a `session`-lifecycle agent keeps between turns. A cache of
-- fs_snapshot, never the state itself: NULL or a dead id means start fresh.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS sandbox_instance TEXT;

-- Checkpoints: the files a `session` agent's turn left, kept by us as well as in the
-- sandbox snapshot, so they can be listed, downloaded and restored. One per turn that
-- changed anything. Small by construction: the agent names a directory and what to leave out.
CREATE TABLE IF NOT EXISTS checkpoints (
    id          TEXT        PRIMARY KEY,
    session_id  TEXT        NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq         INTEGER     NOT NULL,
    label       TEXT,                                -- what was asked in the turn that made it
    digest      TEXT        NOT NULL,                -- of the files' names and contents, not the archive
    size        INTEGER     NOT NULL,
    data        BYTEA,                               -- a .tar.gz of the saved directory, unless it is in the bucket
    blob_key    TEXT,                                -- where in the bucket (store/blobs.py)
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (session_id, seq)
);

-- checkpoints made before the bucket existed
ALTER TABLE checkpoints ADD COLUMN IF NOT EXISTS blob_key TEXT;
ALTER TABLE checkpoints ALTER COLUMN data DROP NOT NULL;
