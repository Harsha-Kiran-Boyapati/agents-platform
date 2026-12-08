import { useState } from 'react'
import { ago, api, stamp } from '../api'
import { go, useLoad } from '../hooks'
import { useSession } from '../session'
import { Chip, CopyId, Crumbs, Empty, Pill, Skeleton, Tile } from '../ui'

export function AgentDetail({ id }: { id: string }) {
  const { value: a } = useLoad(() => api.agent(id), [id])
  const { authed, mine } = useSession()
  const [, again] = useState(0)
  // the public view of a product agent is its definition; sessions are a person's own
  const { value: sessions } = useLoad(() => authed ? api.sessions(id) : Promise.resolve([]), [id, authed])
  const [raw, setRaw] = useState(false)
  if (!a) return <Empty>Loading…</Empty>
  return (
    <>
      <Crumbs trail={[['Agents', '#/platform/agents'], [a.id, null]]} />

      <div className="page" style={{ marginBottom: 6 }}>
        <div style={{ minWidth: 0 }}>
          <div className="row"><h1>{a.name}</h1><Pill>v{a.version}</Pill></div>
          <div className="row" style={{ marginTop: 8 }}>
            <CopyId id={a.id} /><Chip>{a.model.id}</Chip>
          </div>
        </div>
        <div className="row">
          <button className="ghost" onClick={() => setRaw(r => !r)}>
            {raw ? 'Rendered' : 'Raw'}</button>
          {mine(a.owner) && (
            <button className="ghost" title="Private hides this agent and its sessions from everyone but you and the admin"
                    onClick={async () => {
                      await api.updateAgent(a.id, { visibility: a.visibility === 'private' ? 'public' : 'private' })
                      again(n => n + 1); location.reload()
                    }}>{a.visibility === 'private' ? 'Private · make public' : 'Public · make private'}</button>
          )}
          {authed && <button className="primary" onClick={async () => {
            const s = await api.createSession({ agent: a.id }); go(`#/platform/sessions/${s.id}`)
          }}>Start session</button>}
        </div>
      </div>

      <div className="tiles">
        <Tile v={`v${a.version}`} k="Version" />
        <Tile v={a.tools.length ? String(a.tools.length) : 'bash'} k="Tools" />
        <Tile v={String(sessions?.length ?? '—')} k="Sessions" />
        <Tile v={ago(a.updated_at)} k="Last updated" title={stamp(a.updated_at)} />
      </div>

      <div className="panel" style={{ marginTop: 16 }}>
        <h2>{raw ? 'Raw' : 'Configuration'}</h2>
        {raw ? <pre>{JSON.stringify(a, null, 2)}</pre> : (
          <table className="kvt">
            <tbody>
              <tr><td>Model</td><td className="mono">{a.model.id}</td></tr>
              <tr><td>Version</td><td>{a.version}</td></tr>
              <tr><td>Tools</td><td className="mono">{a.tools.length ? 'custom' : 'bash'}</td></tr>
              <tr><td>Created</td><td>{stamp(a.created_at)}</td></tr>
              <tr><td>System</td><td style={{ whiteSpace: 'pre-wrap' }}>{a.system || '—'}</td></tr>
            </tbody>
          </table>
        )}
      </div>

      {authed && <>
      <h2 style={{ marginTop: 22 }}>Sessions</h2>
      <table className="tbl">
        <thead><tr><th>ID</th><th>Name</th><th>Status</th><th>Created</th></tr></thead>
        <tbody>
          {!sessions
            ? <Skeleton cols={[200, 80, 44, 64]} rows={3} />
            : sessions.map(s => (
              <tr key={s.id} onClick={() => go(`#/platform/sessions/${s.id}`)}>
                <td><CopyId id={s.id} /></td>
                <td className={s.title ? 'name' : 'untitled'}>{s.title || '—'}</td>
                <td><Pill status={s.archived_at ? 'archived' : s.status} /></td>
                <td className="dim">{ago(s.created_at)}</td>
              </tr>
            ))}
        </tbody>
      </table>
      {sessions && !sessions.length && <Empty>No sessions from this agent yet.</Empty>}
      </>}
    </>
  )
}
