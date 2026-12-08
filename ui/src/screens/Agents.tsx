import { useMemo, useState } from 'react'
import { type Agent, ago, api } from '../api'
import { go, useLoad } from '../hooks'
import { IPlus } from '../icons'
import { useSession } from '../session'
import { Actions, CopyId, Empty, Filter, FormDialog, Pager, Pill, Search, Skeleton } from '../ui'

const PER = 25

export function NewAgent({ label = 'Create agent', onDone }:
  { label?: string; onDone?: () => void }) {
  return (
    <FormDialog
      trigger={<button className="primary"><IPlus />{label}</button>}
      title="Create agent"
      fields={[
        { key: 'name', label: 'Name', ph: 'researcher' },
        { key: 'model', label: 'Model', ph: 'meta/muse-spark-1.3-contributor' },
        { key: 'system', label: 'System prompt', long: true,
          ph: 'You are terse. Use bash when asked.' },
      ]}
      submit={async v => {
        if (!v.name?.trim()) throw new Error('name is required')
        const a = await api.createAgent({
          name: v.name.trim(), system: v.system || null, model: v.model || undefined })
        go(`#/platform/agents/${a.id}`)
      }}
      onDone={onDone} />
  )
}

export function Agents() {
  const { authed } = useSession()
  const { value: agents, reload } = useLoad(() => api.agents(), [])
  const [q, setQ] = useState('')
  const [sort, setSort] = useState('new')
  const [page, setPage] = useState(0)
  const [sel, setSel] = useState<Set<string>>(new Set())

  const all = useMemo(() => {
    const t = q.trim().toLowerCase()
    const r = (agents ?? []).filter(a =>
      !t || a.name.toLowerCase().includes(t) || a.id.toLowerCase() === t)
    return r.sort((a, b) => sort === 'name' ? a.name.localeCompare(b.name)
      : +new Date(b.created_at) - +new Date(a.created_at))
  }, [agents, q, sort])
  const pages = Math.max(1, Math.ceil(all.length / PER))
  const rows = all.slice(page * PER, page * PER + PER)

  const flip = (id: string) => setSel(s => {
    const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n })

  return (
    <>
      <div className="page">
        <div><h1>Agents</h1>
          <p className="sub">A versioned definition: model, prompt, tools.</p></div>
        {authed && <NewAgent onDone={reload} />}
      </div>

      <div className="filters">
        <Search value={q} onChange={v => { setQ(v); setPage(0) }}
                placeholder="Search by name or exact ID" />
        <Filter label="Sort" value={sort} onChange={v => { setSort(v); setPage(0) }}
                options={[['new', 'Newest'], ['name', 'Name']]} />
      </div>

      {(agents as unknown as { capped?: boolean })?.capped && (
        <div className="errbox"><b>Showing a partial list</b>
          The API has more pages than this screen will follow. Narrow the
          filters, or page through the API directly.</div>)}

      <table className="tbl">
        <thead><tr>
          <th className="pick">
            <input type="checkbox" aria-label="Select all rows"
                   checked={!!rows.length && sel.size === rows.length}
                   onChange={e => setSel(e.target.checked
                     ? new Set(rows.map(a => a.id)) : new Set())} />
          </th>
          <th>ID</th><th>Name</th><th>Model</th><th>Status</th>
          <th>Created</th><th>Last updated</th><th className="acts" />
        </tr></thead>
        <tbody>
          {!agents
            ? <Skeleton cols={[14, 200, 90, 150, 30, 70, 70, 14]} />
            : rows.map((a: Agent) => (
              <tr key={a.id} onClick={() => go(`#/platform/agents/${a.id}`)}>
                <td className="pick" onClick={e => e.stopPropagation()}>
                  <input type="checkbox" aria-label={`Select ${a.name}`}
                         checked={sel.has(a.id)} onChange={() => flip(a.id)} /></td>
                <td><CopyId id={a.id} /></td>
                <td className="name">{a.name}</td>
                <td className="dim mono trunc" title={a.model.id}>{a.model.id}</td>
                <td><Pill status={a.archived_at ? 'archived' : 'active'}>
                  {a.archived_at ? 'Archived' : 'Active'}</Pill></td>
                <td className="dim">{ago(a.created_at)}</td>
                <td className="dim">{ago(a.updated_at)}</td>
                <td className="acts" onClick={e => e.stopPropagation()}>
                  {authed && <Actions label={`More actions for ${a.name}`} items={[
                    { label: 'Open', run: () => go(`#/platform/agents/${a.id}`) },
                    { label: 'Copy ID', run: () => navigator.clipboard?.writeText(a.id) },
                    { label: 'Start session', run: async () => {
                        const s = await api.createSession({ agent: a.id })
                        go(`#/platform/sessions/${s.id}`) } },
                  ]} />}</td>
              </tr>
            ))}
        </tbody>
      </table>
      {agents && !!all.length &&
        <Pager page={page} pages={pages} onPage={setPage}
               total={all.length} shown={rows.length} />}
      {agents && !all.length && (
        q ? <Empty>No agent matches “{q}”.</Empty>
          : <Empty action={authed ? <NewAgent onDone={reload} /> : undefined}>
              No agents yet. An agent is the definition a session runs.</Empty>)}
    </>
  )
}
