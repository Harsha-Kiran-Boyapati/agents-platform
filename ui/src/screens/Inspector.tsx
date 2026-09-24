import * as Tabs from '@radix-ui/react-tabs'
import { useEffect, useMemo, useRef, useState } from 'react'
import { type Ev, type Session, api, clock, num, stamp } from '../api'
import { IPanel } from '../icons'
import { useLoad } from '../hooks'
import { CopyId, Empty, Pill } from '../ui'

const KIND = (t: string) => t.startsWith('span.') ? 'span'
  : t.startsWith('session.') ? 'status' : t.startsWith('user.') ? 'user' : 'agent'

/** The console dims the family and lights the verb, so a column of
 *  `session.thread_status_running` stays scannable. */
const Type = ({ t }: { t: string }) => {
  const i = t.indexOf('.')
  return i < 0 ? <span className="verb">{t}</span> : <>
    <span className="fam">{t.slice(0, i + 1)}</span>
    <span className="verb">{t.slice(i + 1)}</span></>
}

/** Pretty JSON with the keys picked out. Tokenised, not regex-replaced into
 *  HTML -- this renders agent output, so it stays React elements throughout. */
function Json({ value }: { value: unknown }) {
  const text = JSON.stringify(value, null, 2) ?? ''
  return (
    <pre className="ejson">{text.split('\n').map((line, n) => {
      const m = line.match(/^(\s*)"([^"]+)":\s?(.*)$/)
      if (!m) return <div key={n}>{line}</div>
      const [, pad, key, rest] = m
      return (
        <div key={n}>{pad}<span className="k">"{key}"</span>:{' '}
          <span className={/^"/.test(rest) ? 's' : /^[\d-]/.test(rest) ? 'n' : ''}>{rest}</span>
        </div>)
    })}</pre>
  )
}

function EventTable({ rows, picked, onPick }: {
  rows: (Ev & { preview?: string })[]; picked: string | null
  onPick: (e: string | null) => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (picked) ref.current?.querySelector('.erow.sel')?.scrollIntoView({ block: 'nearest' })
  }, [picked])
  return (
    <div className="etable" ref={ref}>
      <div className="ehead"><span>Event</span><span>Preview</span><span>Time</span></div>
      {rows.map(e => (
        <div key={e.id} className={`erow ${KIND(e.type)}${picked === e.id ? ' sel' : ''}`}
             onClick={() => onPick(picked === e.id ? null : e.id)}>
          <span className="ty"><Type t={e.type} /></span>
          <span className="pv">{e.preview}</span>
          <span className="tm">{e.processed_at
            ? clock(e.processed_at) : <span className="queued">queued</span>}</span>
        </div>
      ))}
      {!rows.length && <Empty>No events match this filter.</Empty>}
    </div>
  )
}

const Trigger = ({ v, n }: { v: string; n?: number | null }) => (
  <Tabs.Trigger value={v}>
    {v[0].toUpperCase() + v.slice(1)}
    {n != null && <span className="n">&nbsp;{n ? `(${n})` : '(empty)'}</span>}
  </Tabs.Trigger>
)

export function Inspector({ s, tab, setTab, picked, onPick, nonce, shut, setShut, events }: {
  s: Session; tab: string; setTab: (t: string) => void
  picked: string | null; onPick: (e: string | null) => void; nonce: number
  shut: boolean; setShut: (v: boolean) => void; events: Ev[] | null
}) {
  const { value: threads } = useLoad(() => api.threads(s.id), [s.id, nonce])
  const { value: prev } = useLoad(() => api.events(s.id, true), [s.id, nonce])
  const [filter, setFilter] = useState('all')
  const tools = s.agent_snapshot.tools ?? []

  const rows = useMemo(() => {
    const pv = Object.fromEntries((prev ?? []).map(e => [e.id, e.preview]))
    return (events ?? []).filter(e => filter === 'all' || KIND(e.type) === filter)
      .map(e => ({ ...e, preview: pv[e.id] ?? '' }))
  }, [events, prev, filter])

  const open = picked ? (events ?? []).find(e => e.id === picked) : undefined

  if (shut) return (
    <div className="side shut">
      <button className="ghost icon" onClick={() => setShut(false)}
              title="Show inspector" aria-label="Show inspector"><IPanel /></button>
    </div>
  )
  const inTok = s.usage.input_tokens ?? 0, outTok = s.usage.output_tokens ?? 0

  return (
    <div className="side">
      <Tabs.Root value={tab} onValueChange={setTab} className="tabsroot">
        <Tabs.List className="tabs">
          <Trigger v="session" />
          <Trigger v="events" n={events?.length ?? null} />
          <Trigger v="tools" n={tools.length} />
          <Trigger v="threads" n={threads?.length ?? null} />
          <button className="ghost icon shutbtn" onClick={() => setShut(true)}
                  title="Hide inspector" aria-label="Hide inspector"><IPanel /></button>
        </Tabs.List>

        <Tabs.Content value="session" className="tabbody">
          <div className="body">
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
          </div>
        </Tabs.Content>

        {/* the list keeps its place and the detail opens beneath it, so you can
            walk the log without the row you came from jumping away */}
        <Tabs.Content value="events" className="tabbody split">
          <div className="efilter">
            <select value={filter} onChange={e => setFilter(e.target.value)}>
              <option value="all">All events</option>
              <option value="agent">agent.*</option>
              <option value="user">user.*</option>
              <option value="status">session.*</option>
              <option value="span">span.*</option>
            </select>
            <span className="n">{rows.length}</span>
          </div>
          {events
            ? <EventTable rows={rows} picked={picked} onPick={onPick} />
            : <Empty>Loading…</Empty>}
          {open && (
            <div className="edetail">
              <div className="ehdr">
                <span>Event <b><Type t={open.type} /></b></span>
                <span className="sp" />
                <span className="mono id" title={open.id}>{open.id}</span>
                <button className="ghost icon" title="Close"
                        onClick={() => onPick(null)}>×</button>
              </div>
              <div className="ebody">
                <div className="when">{open.processed_at ? stamp(open.processed_at)
                  : 'queued — never processed'}</div>
                <Json value={Object.fromEntries(Object.entries(open)
                  .filter(([k]) => !['id', 'type', 'processed_at'].includes(k)))} />
              </div>
            </div>
          )}
        </Tabs.Content>

        <Tabs.Content value="tools" className="tabbody">
          <div className="body">
            {tools.length ? (
              <table className="kvt"><tbody>
                {(tools as { name?: string; description?: string }[]).map((t, i) => (
                  <tr key={i}><td className="mono">{t.name ?? `tool ${i}`}</td>
                    <td>{t.description ?? '—'}</td></tr>
                ))}
              </tbody></table>
            ) : <Empty>The agent runs the built-in bash tool.</Empty>}
          </div>
        </Tabs.Content>

        <Tabs.Content value="threads" className="tabbody">
          <div className="body">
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
          </div>
        </Tabs.Content>
      </Tabs.Root>
    </div>
  )
}
