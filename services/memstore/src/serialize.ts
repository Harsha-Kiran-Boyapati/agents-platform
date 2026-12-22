// Response objects, shaped like Anthropic's BetaManagedAgents* types.
// Fields marked "extension" are ours and not in Anthropic's API.

const iso = (d: Date | null | undefined) => (d ? new Date(d).toISOString() : null);

export function storeOut(r: any) {
  return {
    type: 'memory_store' as const,
    id: r.id,
    name: r.name,
    owner: r.owner, // extension: the platform key id that owns it, or 'admin'
    created_at: iso(r.created_at),
    updated_at: iso(r.updated_at),
    archived_at: iso(r.archived_at),
    last_sequence: r.last_sequence, // extension: sequence of the newest write in this store
    memory_count: r.memory_count, // extension
  };
}

export function memoryOut(r: any, view: 'basic' | 'full') {
  return {
    type: 'memory' as const,
    id: r.id,
    memory_store_id: r.store_id,
    path: r.path,
    content: view === 'full' ? r.content : null,
    content_sha256: r.content_sha256,
    content_size_bytes: r.content_size_bytes,
    memory_version_id: r.head_version_id,
    version: r.version, // extension: per-memory counter, usable as a precondition
    created_at: iso(r.created_at),
    updated_at: iso(r.updated_at),
  };
}

export function versionOut(r: any, view: 'basic' | 'full') {
  return {
    type: 'memory_version' as const,
    id: r.id,
    memory_id: r.memory_id,
    memory_store_id: r.store_id,
    operation: r.operation,
    path: r.path,
    content: view === 'full' ? r.content : null,
    content_sha256: r.content_sha256,
    content_size_bytes: r.content_size_bytes,
    created_by: r.created_by,
    created_at: iso(r.created_at),
    redacted_at: iso(r.redacted_at),
    redacted_by: r.redacted_by ?? null,
    version: r.version, // extension
    sequence: r.sequence, // extension: store-wide write counter, for "changes since N"
  };
}
