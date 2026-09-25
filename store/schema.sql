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
