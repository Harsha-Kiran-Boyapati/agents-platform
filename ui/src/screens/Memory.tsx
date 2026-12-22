import { useEffect, useState } from 'react'
import { ago, stamp } from '../api'
import { go, useLoad } from '../hooks'
import { IFile, IFolder, IPlus } from '../icons'
import { type Memory, MemError, type Prefix, type Store, type Version, bytes, mem } from '../memory'
import { useSession } from '../session'
import { Actions, CopyId, Crumbs, Empty, FormDialog, Pill, Skeleton, Tile } from '../ui'

const PATH_HINT = 'lowercase letters, digits, _ . - and /, starting with /'

function NewStore({ onDone }: { onDone: () => void }) {
  return (
    <FormDialog
      trigger={<button className="primary"><IPlus />New store</button>}
      title="New memory store" cta="Create"
      fields={[{ key: 'name', label: 'Name', ph: 'career-coach' }]}
      submit={async v => {
        const name = (v.name ?? '').trim()
        if (!name) throw new Error('give the store a name')
        const s = await mem.createStore(name)
        go(`/platform/memory/${s.id}`)
      }}
      onDone={onDone} />
  )
}

async function removeStore(s: Store, after: () => void) {
  if (!confirm(`Delete "${s.name}" and its ${s.memory_count} memories? This can't be undone.`)) return
  await mem.deleteStore(s.id)
  after()
}

/** Every store the caller owns; the admin sees everyone's, with an owner column. */
export function MemoryStores() {
  const { admin } = useSession()
  const [archived, setArchived] = useState(false)
  const { value: stores, reload, error } = useLoad(() => mem.stores(archived), [archived])
  return (
    <>
      <div className="page">
        <div><h1>Memory</h1>
          <p className="sub">Stores of small text memories that agents read and write, every change versioned.</p></div>
        <div className="row">
          <label className="row dim" style={{ fontSize: 13 }}>
            <input type="checkbox" checked={archived} onChange={e => setArchived(e.target.checked)} />
            Show archived</label>
          <NewStore onDone={reload} />
        </div>
      </div>
      {error && <div className="errbox"><b>Could not load memory stores</b>{String(error)}</div>}
      <table className="tbl">
        <thead><tr>
          <th>Name</th><th>ID</th>{admin && <th>Owner</th>}<th>Memories</th><th>Status</th><th>Created</th>
          <th className="acts" />
        </tr></thead>
        <tbody>
          {!stores && !error
            ? <Skeleton cols={admin ? [140, 200, 90, 50, 60, 80, 14] : [140, 200, 50, 60, 80, 14]} />
            : (stores ?? []).map(s => (
              <tr key={s.id} onClick={() => go(`/platform/memory/${s.id}`)}>
                <td className="name">{s.name}</td>
                <td><CopyId id={s.id} /></td>
                {admin && <td className="dim mono">{s.owner}</td>}
                <td>{s.memory_count}</td>
                <td><Pill status={s.archived_at ? 'archived' : 'active'}>{s.archived_at ? 'Archived' : 'Active'}</Pill></td>
                <td className="dim" title={stamp(s.created_at)}>{ago(s.created_at)}</td>
                <td className="acts">
                  <Actions label={`More actions for ${s.name}`} items={[
                    { label: 'Archive', disabled: !!s.archived_at, run: async () => {
                        if (!confirm(`Archive "${s.name}"? It becomes read-only, and this can't be undone.`)) return
                        await mem.archiveStore(s.id); reload() } },
                    { label: 'Delete', danger: true, run: () => removeStore(s, reload) },
                  ]} />
                </td>
              </tr>
            ))}
        </tbody>
      </table>
      {stores && !stores.length &&
        <Empty action={<NewStore onDone={reload} />}>
          No memory stores yet. Create one, then give an agent its ID.</Empty>}
    </>
  )
}

/** The folder trail above the listing: / › users › u1 */
function PathCrumbs({ prefix, onGo }: { prefix: string; onGo: (p: string) => void }) {
  const parts = prefix.split('/').filter(Boolean)
  return (
    <div className="row mono" style={{ fontSize: 13, gap: 4, flexWrap: 'wrap' }}>
      <a onClick={() => onGo('/')} style={{ cursor: 'pointer' }}>/</a>
      {parts.map((p, i) => (
        <span key={i} className="row" style={{ gap: 4 }}>
          <a style={{ cursor: 'pointer' }} onClick={() => onGo('/' + parts.slice(0, i + 1).join('/') + '/')}>{p}</a>
          <span className="dim">/</span>
        </span>
      ))}
    </div>
  )
}

function explain(e: unknown): string {
  if (e instanceof MemError) {
    if (e.type === 'memory_precondition_failed_error') return 'Someone else changed this memory since you opened it. Reload it to see their version, then edit again.'
    if (e.type === 'memory_path_conflict_error') return e.message.replace(/^a memory/, 'A memory') + '. Pick another path.'
  }
  return (e as Error).message
}

/** Create or edit one memory. Saving sends the version it was opened at. */
function Editor({ storeId, memory, prefix, onSaved, onCancel }: {
  storeId: string; memory: Memory | null; prefix: string
  onSaved: (m: Memory) => void; onCancel: () => void
}) {
  const [path, setPath] = useState(memory?.path ?? prefix)
  const [content, setContent] = useState(memory?.content ?? '')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const save = async () => {
    setBusy(true); setErr(null)
    try {
      const p = path.trim()
      const m = memory
        ? await mem.update(storeId, memory.id, {
            ...(p !== memory.path ? { path: p } : {}),
            ...(content !== memory.content ? { content } : {}),
          }, memory.version)
        : await mem.create(storeId, p, content)
      onSaved(m)
    } catch (e) { setErr(explain(e)) } finally { setBusy(false) }
  }
  return (
    <div className="panel">
      <h2>{memory ? 'Edit memory' : 'New memory'}</h2>
      <div className="field">
        <label htmlFor="mpath">Path</label>
        <input id="mpath" className="mono" value={path} placeholder="/notes/today.md"
               onChange={e => setPath(e.target.value)} />
        <div className="dim" style={{ fontSize: 12, marginTop: 4 }}>{PATH_HINT}</div>
      </div>
      <div className="field">
        <label htmlFor="mcontent">Content</label>
        <textarea id="mcontent" className="mono" style={{ minHeight: 260 }} value={content}
                  onChange={e => setContent(e.target.value)} />
      </div>
      {err && <div className="errbox"><b>Could not save</b>{err}</div>}
      <div className="row" style={{ justifyContent: 'flex-end', marginTop: 10 }}>
        <button onClick={onCancel}>Cancel</button>
        <button className="primary" disabled={busy} onClick={save}>{busy ? 'Saving…' : 'Save'}</button>
      </div>
    </div>
  )
}

/** One memory: its content, and its kept versions underneath. */
function Viewer({ storeId, memoryId, writable, onEdit, onDeleted }: {
  storeId: string; memoryId: string; writable: boolean
  onEdit: (m: Memory) => void; onDeleted: () => void
}) {
  const { value: m, error } = useLoad(() => mem.memory(storeId, memoryId), [storeId, memoryId])
  const { value: versions } = useLoad(() => mem.versions(storeId, memoryId), [storeId, memoryId, m?.version])
  const [shown, setShown] = useState<Version | null>(null)
  useEffect(() => setShown(null), [memoryId])
  if (error) return <div className="errbox"><b>Could not open this memory</b>{explain(error)}</div>
  if (!m) return <div className="panel"><div className="sk" style={{ width: 220 }} /></div>
  const body = shown ? shown.content : m.content
  return (
    <>
      <div className="panel">
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <h2 className="mono" style={{ margin: 0, wordBreak: 'break-all' }}>{shown?.path ?? m.path}</h2>
          {writable && !shown && (
            <div className="row">
              <button className="ghost" onClick={() => onEdit(m)}>Edit</button>
              <Actions label="More actions for this memory" items={[
                { label: 'Delete', danger: true, run: async () => {
                    if (!confirm(`Delete ${m.path}? Its kept versions stay in the history.`)) return
                    try { await mem.remove(storeId, m.id, m.version); onDeleted() }
                    catch (e) { alert(explain(e)) } } },
              ]} />
            </div>
          )}
          {shown && <button className="ghost" onClick={() => setShown(null)}>Back to current</button>}
        </div>
        <div className="row dim" style={{ fontSize: 12.5, margin: '6px 0 10px', flexWrap: 'wrap' }}>
          <CopyId id={m.id} />
          <span>{shown ? `version ${shown.version}, ${shown.operation}` : `version ${m.version}`}</span>
          <span>{bytes(shown ? shown.content_size_bytes : m.content_size_bytes)}</span>
          <span title={stamp(shown?.created_at ?? m.updated_at)}>{ago(shown?.created_at ?? m.updated_at)}</span>
        </div>
        {shown?.redacted_at
          ? <Empty>This version was redacted.</Empty>
          : <pre style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 520 }}>{body || ' '}</pre>}
      </div>
      <h2 style={{ marginTop: 18 }}>Versions</h2>
      <table className="tbl">
        <thead><tr><th>Version</th><th>Change</th><th>Path</th><th>Size</th><th>By</th><th>When</th></tr></thead>
        <tbody>
          {!versions ? <Skeleton cols={[40, 60, 140, 50, 90, 70]} rows={2} />
            : versions.map(v => (
              <tr key={v.id} className={shown?.id === v.id ? 'on' : ''} onClick={async () => {
                if (v.id === m.memory_version_id) { setShown(null); return }
                setShown(await mem.version(storeId, v.id))
              }}>
                <td>v{v.version}{v.id === m.memory_version_id && <span className="dim"> · current</span>}</td>
                <td>{v.operation}</td>
                <td className="mono">{v.path ?? '—'}</td>
                <td className="dim">{bytes(v.content_size_bytes)}</td>
                <td className="dim mono">{v.created_by?.api_key_id ?? '—'}</td>
                <td className="dim" title={stamp(v.created_at)}>{ago(v.created_at)}</td>
              </tr>
            ))}
        </tbody>
      </table>
      <p className="sub">Only the newest few versions of each memory are kept.</p>
    </>
  )
}

type Pane = { kind: 'none' } | { kind: 'view'; id: string } | { kind: 'new' } | { kind: 'edit'; memory: Memory }

/** One store: a folder browser on the left, the open memory on the right. */
export function MemoryStore({ id }: { id: string }) {
  const { value: store, reload: reloadStore, error } = useLoad(() => mem.store(id), [id])
  const [prefix, setPrefix] = useState('/')
  const { value: items, reload } = useLoad(() => mem.list(id, prefix), [id, prefix])
  const [pane, setPane] = useState<Pane>({ kind: 'none' })
  const refresh = () => { reload(); reloadStore() }
  if (error) return (
    <>
      <Crumbs trail={[['Memory', '/platform/memory'], [id, null]]} />
      <div className="errbox"><b>Could not open this store</b>{explain(error)}</div>
    </>
  )
  if (!store) return <Empty>Loading…</Empty>
  const writable = !store.archived_at
  const open = pane.kind === 'view' ? pane.id : pane.kind === 'edit' ? pane.memory.id : null
  return (
    <>
      <Crumbs trail={[['Memory', '/platform/memory'], [store.id, null]]} />
      <div className="page" style={{ marginBottom: 6 }}>
        <div style={{ minWidth: 0 }}>
          <div className="row"><h1>{store.name}</h1>
            <Pill status={store.archived_at ? 'archived' : 'active'}>{store.archived_at ? 'Archived' : 'Active'}</Pill></div>
          <div className="row" style={{ marginTop: 8 }}><CopyId id={store.id} /></div>
        </div>
        <div className="row">
          {writable && <button className="primary" onClick={() => setPane({ kind: 'new' })}><IPlus />New memory</button>}
          <Actions label="More actions for this store" items={[
            { label: 'Archive', disabled: !writable, run: async () => {
                if (!confirm(`Archive "${store.name}"? It becomes read-only, and this can't be undone.`)) return
                await mem.archiveStore(store.id); reloadStore() } },
            { label: 'Delete', danger: true, run: () => removeStore(store, () => go('/platform/memory')) },
          ]} />
        </div>
      </div>
      <div className="tiles">
        <Tile v={String(store.memory_count)} k="Memories" />
        <Tile v={String(store.last_sequence)} k="Writes" title="Every create, edit and delete counts one" />
        <Tile v={ago(store.updated_at)} k="Last changed" title={stamp(store.updated_at)} />
        <Tile v={ago(store.created_at)} k="Created" title={stamp(store.created_at)} />
      </div>

      <div className="memgrid">
        <div>
          <div className="panel" style={{ padding: '10px 12px' }}><PathCrumbs prefix={prefix} onGo={p => setPrefix(p)} /></div>
          <table className="tbl memlist">
            <tbody>
              {!items ? <Skeleton cols={[180, 50]} rows={4} />
                : items.map(it => it.type === 'memory_prefix'
                  ? (
                    <tr key={it.path} onClick={() => setPrefix((it as Prefix).path)}>
                      <td className="name"><span className="row"><IFolder />{it.path.slice(prefix.length)}</span></td>
                      <td />
                    </tr>
                  ) : (
                    <tr key={it.id} className={open === it.id ? 'on' : ''}
                        onClick={() => setPane({ kind: 'view', id: (it as Memory).id })}>
                      <td className="name"><span className="row"><IFile />{it.path.slice(prefix.length)}</span></td>
                      <td className="dim">{bytes((it as Memory).content_size_bytes)}</td>
                    </tr>
                  ))}
            </tbody>
          </table>
          {items && !items.length && (
            <Empty>{prefix === '/' ? 'This store is empty.' : 'Nothing here any more.'}</Empty>
          )}
        </div>
        <div style={{ minWidth: 0 }}>
          {pane.kind === 'none' && <Empty>Pick a memory to read it, or create one.</Empty>}
          {pane.kind === 'view' && (
            <Viewer key={pane.id} storeId={id} memoryId={pane.id} writable={writable}
                    onEdit={m => setPane({ kind: 'edit', memory: m })}
                    onDeleted={() => { setPane({ kind: 'none' }); refresh() }} />
          )}
          {(pane.kind === 'new' || pane.kind === 'edit') && (
            <Editor key={pane.kind === 'edit' ? pane.memory.id : 'new'} storeId={id}
                    memory={pane.kind === 'edit' ? pane.memory : null}
                    prefix={prefix === '/' ? '/' : prefix}
                    onCancel={() => setPane(pane.kind === 'edit' ? { kind: 'view', id: pane.memory.id } : { kind: 'none' })}
                    onSaved={m => { setPane({ kind: 'view', id: m.id }); refresh() }} />
          )}
        </div>
      </div>
    </>
  )
}
