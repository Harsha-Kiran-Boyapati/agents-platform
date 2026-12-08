import { useMemo, useState } from 'react'
import { ago, api, num } from '../api'
import { go, useLoad } from '../hooks'
import { IPlus } from '../icons'
import { useSession } from '../session'
import { Actions, BulkBar, Chip, CopyId, Empty, Filter, FormDialog, Pager, Pill, Search,
         Skeleton } from '../ui'

const PER = 25
import { NewAgent } from './Agents'

function NewSession({ onDone }: { onDone?: () => void }) {
  const { value: agents } = useLoad(() => api.agents(), [])
  if (!agents) return null
  if (!agents.length) return <NewAgent onDone={onDone} />
  return (
    <FormDialog
      trigger={<button className="primary"><IPlus />Create session</button>}
      title="Create session"
      fields={[
        { key: 'agent', label: 'Agent',
          options: agents.map(a => [a.id, `${a.name} · v${a.version}`] as [string, string]) },
        { key: 'title', label: 'Name (optional)', ph: 'what this run is for' },
        { key: 'first', label: 'First message (optional)', ph: 'run: echo hello', long: true },
      ]}
      submit={async v => {
        const body: Record<string, unknown> = { agent: v.agent, title: v.title || null }
        if (v.first?.trim()) body.initial_events =
          [{ type: 'user.message', content: [{ type: 'text', text: v.first.trim() }] }]
        const s = await api.createSession(body)
        go(`#/platform/sessions/${s.id}`)
      }}
      onDone={onDone} />
  )
}

export function Sessions() {
  const { authed, mine } = useSession()
  const { value: sessions, reload } = useLoad(() => api.sessions(), [])
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('all')
  const [agent, setAgent] = useState('all')
  const [page, setPage] = useState(0)
  const [sel, setSel] = useState<Set<string>>(new Set())

  const names = useMemo(() =>
    [...new Set((sessions ?? []).map(s => s.agent_name).filter(Boolean))] as string[],
    [sessions])

  const all = useMemo(() => {
    const t = q.trim().toLowerCase()
    return (sessions ?? []).filter(s =>
      (!t || s.id.toLowerCase().includes(t) || (s.title ?? '').toLowerCase().includes(t)) &&
      (status === 'all' || s.status === status) &&
      (agent === 'all' || s.agent_name === agent))
  }, [sessions, q, status, agent])
  const pages = Math.max(1, Math.ceil(all.length / PER))
  const rows = all.slice(page * PER, page * PER + PER)

  const flip = (id: string) => setSel(s => {
    const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n })
  const on = (v: string) => (nv: string) => {
    ({ status: setStatus, agent: setAgent, q: setQ } as Record<string, (x: string) => void>)
      [v](nv); setPage(0) }

  /** Bulk verbs run one at a time: the failures are the interesting part
   *  (a running session refuses), so we surface the first one rather than
   *  swallowing it in a Promise.all. */
  const bulk = (fn: (id: string) => Promise<unknown>) => async () => {
    for (const id of sel) { try { await fn(id) } catch { /* reported by reload */ } }
    setSel(new Set()); reload()
  }

  return (
    <>
      <div className="page">
        <div><h1>Sessions</h1>
          <p className="sub">One workspace and its log. Steer a run, or read one back.</p></div>
        {authed && <NewSession onDone={reload} />}
      </div>

      <div className="filters">
        <Search value={q} onChange={on('q')} placeholder="Find session by ID or name" />
        <Filter label="Status" value={status} onChange={on('status')} options={[
          ['all', 'All'], ['idle', 'Idle'], ['running', 'Running'],
          ['terminated', 'Terminated']]} />
        <Filter label="Agent" value={agent} onChange={on('agent')}
                options={[['all', 'All'], ...names.map(n => [n, n] as [string, string])]} />
      </div>

      <BulkBar n={sel.size} onClear={() => setSel(new Set())} items={[
        { label: 'Archive', run: bulk(api.archive) },
        { label: 'Delete', danger: true, run: bulk(api.remove) },
      ]} />

      {(sessions as unknown as { capped?: boolean })?.capped && (
        <div className="errbox"><b>Showing a partial list</b>
          The API has more pages than this screen will follow. Narrow the
          filters, or page through the API directly.</div>)}

      <table className="tbl">
        <thead><tr>
          <th className="pick">
            <input type="checkbox" aria-label="Select all rows"
                   checked={!!rows.length && sel.size === rows.length}
                   onChange={e => setSel(e.target.checked
                     ? new Set(rows.map(s => s.id)) : new Set())} />
          </th>
          <th>ID</th><th>Name</th><th>Status</th><th>Agent</th>
          <th>Tokens</th><th>Created</th><th className="acts" />
        </tr></thead>
        <tbody>
          {!sessions
            ? <Skeleton cols={[14, 200, 80, 44, 80, 60, 64, 14]} />
            : rows.map(s => (
              <tr key={s.id} onClick={() => go(`#/platform/sessions/${s.id}`)}>
                <td className="pick" onClick={e => e.stopPropagation()}>
                  <input type="checkbox" aria-label={`Select ${s.title || s.id}`}
                         checked={sel.has(s.id)} onChange={() => flip(s.id)} /></td>
                <td><CopyId id={s.id} /></td>
                <td className={s.title ? 'name' : 'untitled'}>{s.title || '—'}</td>
                <td><Pill status={s.archived_at ? 'archived' : s.status} /></td>
                <td>{s.agent_name && <Chip>{s.agent_name}</Chip>}</td>
                <td className="dim mono">
                  {(s.usage.input_tokens || s.usage.output_tokens)
                    ? `${num(s.usage.input_tokens)} / ${num(s.usage.output_tokens)}` : '—'}</td>
                <td className="dim">{ago(s.created_at)}</td>
                <td className="acts" onClick={e => e.stopPropagation()}>
                  {mine(s.owner) && <Actions label={`More actions for ${s.title || s.id}`} items={[
                    { label: 'Open', run: () => go(`#/platform/sessions/${s.id}`) },
                    { label: 'Copy ID', run: () => navigator.clipboard?.writeText(s.id) },
                    { label: 'Interrupt', disabled: s.status !== 'running',
                      run: async () => { await api.interrupt(s.id); reload() } },
                    { label: 'Archive', disabled: !!s.archived_at || s.status === 'running',
                      run: async () => { await api.archive(s.id); reload() } },
                    { label: 'Delete', danger: true, disabled: s.status === 'running',
                      run: async () => { await api.remove(s.id); reload() } },
                  ]} />}</td>
              </tr>
            ))}
        </tbody>
      </table>
      {sessions && !!all.length &&
        <Pager page={page} pages={pages} onPage={setPage}
               total={all.length} shown={rows.length} />}
      {sessions && !all.length && (
        (q || status !== 'all' || agent !== 'all')
          ? <Empty>No session matches these filters.</Empty>
          : <Empty action={authed ? <NewSession onDone={reload} /> : undefined}>
              No sessions yet. Start one from an agent.</Empty>)}
    </>
  )
}
