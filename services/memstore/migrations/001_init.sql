-- Owners are the platform's: an invite key id (key_...) or 'admin'. The keys
-- themselves live in the platform's database and are only read from here.

CREATE TABLE memory_stores (
  id             text PRIMARY KEY,
  owner          text NOT NULL,
  name           text NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  archived_at    timestamptz,
  last_sequence  bigint NOT NULL DEFAULT 0,   -- ticks on every memory write in the store
  memory_count   integer NOT NULL DEFAULT 0
);
CREATE INDEX memory_stores_owner_created ON memory_stores (owner, created_at DESC, id DESC);
CREATE INDEX memory_stores_created ON memory_stores (created_at DESC, id DESC);

-- The live head of each memory. Deleting a memory removes its row; its versions stay.
CREATE TABLE memories (
  id                  text PRIMARY KEY,
  store_id            text NOT NULL REFERENCES memory_stores(id) ON DELETE CASCADE,
  path                text COLLATE "C" NOT NULL,
  content             text NOT NULL,
  content_sha256      text NOT NULL,
  content_size_bytes  integer NOT NULL,
  version             integer NOT NULL,       -- per-memory counter, 1 on create
  head_version_id     text NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now(),
  UNIQUE (store_id, path)
);

CREATE TABLE memory_versions (
  id                  text PRIMARY KEY,
  store_id            text NOT NULL REFERENCES memory_stores(id) ON DELETE CASCADE,
  memory_id           text NOT NULL,          -- no FK: versions outlive their memory
  version             integer NOT NULL,
  sequence            bigint NOT NULL,        -- store-wide, gapless, increasing
  operation           text NOT NULL CHECK (operation IN ('created','modified','deleted')),
  path                text COLLATE "C",
  content             text,
  content_sha256      text,
  content_size_bytes  integer,
  created_by          jsonb,
  api_key_id          text,
  created_at          timestamptz NOT NULL DEFAULT now(),
  redacted_at         timestamptz,
  redacted_by         jsonb,
  UNIQUE (store_id, sequence),
  UNIQUE (memory_id, version)
);
CREATE INDEX memory_versions_memory ON memory_versions (memory_id, version DESC);
