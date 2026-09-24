import * as Tabs from '@radix-ui/react-tabs'
import { useEffect, useRef, useState } from 'react'
import { type Ev, type Session, api, clock, num, stamp } from '../api'
import { useLoad } from '../hooks'
import { IPanel } from '../icons'
import { CopyId, Empty, Pill } from '../ui'

const KIND = (t: string) => t.startsWith('span.') ? 'span'
  : t.startsWith('session.') ? 'status' : t.startsWith('user.') ? 'user' : 'agent'
const FILTERS = ['all', 'agent', 'user', 'status', 'span'] as const

function EventList({ id, picked, onPick, nonce }: {
  id: string; picked: string | null; onPick: (e: string | null) => void; nonce: number
}) {
  const [filter, setFilter] = useState<string>('all')
  const { value: full } = useLoad(() => api.events(id), [id, nonce])
  const { value: prev } = useLoad(() => api.events(id, true), [id, nonce])
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (picked) ref.current?.querySelector('.evrow.open')
      ?.scrollIntoView({ block: 'nearest' })
  }, [picked])
  if (!full) return <Empty>Loading…</Empty>
  const pv = Object.fromEntries((prev ?? []).map(e => [e.id, e.preview]))
  const rows = full.filter(e => filter === 'all' || KIND(e.type) === filter)
  return (
    <div ref={ref}>
      <div className="filterbar">
        {FILTERS.map(f => (
          <button key={f} className={f === filter ? 'on' : ''}
                  onClick={() => setFilter(f)}>{f}</button>
        ))}
      </div>
      {rows.length ? rows.map((e: Ev) => {
        const open = picked === e.id
        const { id: _i, type: _t, processed_at: _p, ...payload } = e
        return (
          <div key={e.id} className={`evrow ${KIND(e.type)}${open ? ' open' : ''}`}
               onClick={() => onPick(open ? null : e.id)}>
            <span className="ty">{e.type}</span>
            <span className="tm">{e.processed_at
              ? clock(e.processed_at) : <Pill status="queued">queued</Pill>}</span>
            {pv[e.id] && <span className="pv">{pv[e.id]}</span>}
            {open && (
              <div className="evjson" onClick={ev => ev.stopPropagation()}>
                <div className="evhead">
                  <span className="mono">{e.id}</span>
                  <button className="ghost" onClick={() =>
                    navigator.clipboard?.writeText(JSON.stringify(e, null, 2))}>copy</button>
                </div>
                <pre>{Object.keys(payload).length
                  ? JSON.stringify(payload, null, 2) : '(no payload)'}</pre>
              </div>
            )}
          </div>
        )
      }) : <Empty>(empty)</Empty>}
    </div>
  )
}

/** The console labels a tab with its count, and dims the ones that are empty,
 *  so you know not to click before you click. */
const Trigger = ({ v, n }: { v: string; n?: number | null }) => (
  <Tabs.Trigger value={v}>
    {v[0].toUpperCase() + v.slice(1)}
    {n != null && <span className="n">&nbsp;{n ? `(${n})` : '(empty)'}</span>}
  </Tabs.Trigger>
)

export function Inspector({ s, tab, setTab, picked, onPick, nonce, shut, setShut }: {
  s: Session; tab: string; setTab: (t: string) => void
  picked: string | null; onPick: (e: string | null) => void; nonce: number
  shut: boolean; setShut: (v: boolean) => void
}) {
  const { value: threads } = useLoad(() => api.threads(s.id), [s.id, nonce])
  const { value: events } = useLoad(() => api.events(s.id), [s.id, nonce])
  const tools = s.agent_snapshot.tools ?? []

  if (shut) return (
    <div className="side shut">
      <button className="ghost icon" onClick={() => setShut(false)}
              title="Show inspector" aria-label="Show inspector"><IPanel /></button>
    </div>
  )
  const inTok = s.usage.input_tokens ?? 0, outTok = s.usage.output_tokens ?? 0
  return (
    <div className="side">
      <Tabs.Root value={tab} onValueChange={setTab}>
        <Tabs.List className="tabs">
          <Trigger v="session" />
          <Trigger v="events" n={events?.length ?? null} />
          <Trigger v="tools" n={tools.length} />
          <Trigger v="threads" n={threads?.length ?? null} />
          <button className="ghost icon shutbtn" onClick={() => setShut(true)}
                  title="Hide inspector" aria-label="Hide inspector"><IPanel /></button>
        </Tabs.List>
        <div className="body">
          <Tabs.Content value="session">
            <table className="kvt">
              <thead><tr><th>Session</th><th>Value</th></tr></thead>
              <tbody>
                <tr><td>ID</td><td><CopyId id={s.id} /></td></tr>
                <tr><td>Status</td><td>
                  <Pill status={s.archived_at ? 'archived' : s.status} /></td></tr>
                <tr><td>Created</td><td>{stamp(s.created_at)}</td></tr>
                <tr><td>Updated</td><td>{stamp(s.updated_at)}</td></tr>
                <tr><td>Agent</td><td>{s.agent_snapshot.name} · v{s.agent_snapshot.version}</td></tr>
                <tr><td>Model</td><td className="mono">{s.agent_snapshot.model.id}</td></tr>
                <tr><td>Sandbox</td><td className="mono">{s.sandbox_id || '—'}</td></tr>
              </tbody>
            </table>

            <h2 style={{ margin: '18px 0 8px' }}>Usage</h2>
            <table className="kvt">
              <thead><tr><th>Usage</th><th>Session total</th></tr></thead>
              <tbody>
                <tr><td>Input tokens</td><td className="mono">{num(inTok)}</td></tr>
                <tr><td>Output tokens</td><td className="mono">{num(outTok)}</td></tr>
                <tr><td>Events</td><td className="mono">{events?.length ?? '—'}</td></tr>
              </tbody>
            </table>
          </Tabs.Content>

          <Tabs.Content value="events">
            <EventList id={s.id} picked={picked} onPick={onPick} nonce={nonce} />
          </Tabs.Content>

          <Tabs.Content value="tools">
            {tools.length ? (
              <table className="kvt"><tbody>
                {(tools as { name?: string; description?: string }[]).map((t, i) => (
                  <tr key={i}><td className="mono">{t.name ?? `tool ${i}`}</td>
                    <td>{t.description ?? '—'}</td></tr>
                ))}
              </tbody></table>
            ) : <Empty>The agent runs the built-in bash tool.</Empty>}
          </Tabs.Content>

          <Tabs.Content value="threads">
            {threads?.length ? (
              <table className="kvt">
                <thead><tr><th>Thread</th><th>Agent</th></tr></thead>
                <tbody>
                  {threads.map(t => (
                    <tr key={t.id}>
                      <td><CopyId id={t.id} /></td>
                      <td>{t.agent_name}{' '}
                        <Pill status={t.status}>{t.parent_thread_id ? 'child' : 'primary'}</Pill>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <Empty>(empty)</Empty>}
          </Tabs.Content>
        </div>
      </Tabs.Root>
    </div>
  )
}
