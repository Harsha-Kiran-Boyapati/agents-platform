import { useCallback, useState } from 'react'
import { type Ev, ago, api, dur, num, stamp } from '../api'
import { go, useLoad, useResizable, useSessionStream } from '../hooks'
import { Actions, Chip, CopyId, Crumbs, Empty, FormDialog, Pill, Tile } from '../ui'
import { Inspector } from './Inspector'
import { Transcript } from './Transcript'

/** The composer keeps its own state, so a draft survives every refresh the
 *  event stream triggers. The vanilla version rebuilt this node on each tick
 *  and destroyed whatever you were typing. */
function Composer({ id, locked, onSent }: {
  id: string; locked: boolean; onSent: () => void
}) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  if (locked) return <div className="locked">Session ended — no further input.</div>
  const send = async () => {
    const t = text.trim(); if (!t || busy) return
    setBusy(true)
    try { setText(''); await api.send(id, t); onSent() }
    catch { setText(t) }                       // put the draft back if it failed
    finally { setBusy(false) }
  }
  return (
    <>
      <div className="composer">
        <textarea
          rows={1} value={text} placeholder="Send a message to the agent"
          onChange={e => {
            setText(e.target.value)
            e.target.style.height = 'auto'
            e.target.style.height = Math.min(e.target.scrollHeight, 160) + 'px'
          }}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send() }
          }} />
        <button className="send" disabled={busy || !text.trim()} onClick={send}
                title="Send  (Enter)" aria-label="Send">↑</button>
      </div>
    </>
  )
}

export function SessionDetail({ id }: { id: string }) {
  const [nonce, bump] = useState(0) as unknown as [number, (n: (x: number) => number) => void]
  const refresh = useCallback(() => bump(n => n + 1), [])
  const { value: s } = useLoad(() => api.session(id), [id, nonce])
  const { value: blocks } = useLoad(() => api.transcript(id), [id, nonce])
  const { value: events } = useLoad(() => api.events(id), [id, nonce])
  const [tab, setTab] = useState('session')
  const [picked, setPicked] = useState<string | null>(null)
  const [shut, setShut] = useState(() => localStorage.getItem('side-shut') === '1')
  const side = useResizable('side-w', 360, 260, 720)

  useSessionStream(id, refresh, s?.status === 'terminated' || !!s?.archived_at)

  if (!s) return <Empty>Loading…</Empty>
  const pick = (evId: string) => { setTab('events'); setPicked(evId) }
  const setSide = (open: boolean) => {
    setShut(!open)
    try { localStorage.setItem('side-shut', open ? '0' : '1') } catch { /* private mode */ }
  }
  // the transcript has no timestamps of its own; the event log does
  const at: Record<string, number> = {}
  for (const e of (events ?? []) as Ev[])
    if (e.processed_at) at[e.id] = new Date(e.processed_at).getTime()
  const inTok = s.usage.input_tokens ?? 0, outTok = s.usage.output_tokens ?? 0

  return (
    <>
      <Crumbs trail={[['Sessions', '#/sessions'], [s.id, null]]} />

      <div className="page" style={{ marginBottom: 6 }}>
        <div style={{ minWidth: 0 }}>
          <div className="row">
            {/* the id is mono, a name the person typed is not */}
            <h1 className={s.title ? '' : 'mono'} style={{ fontSize: s.title ? 22 : 18 }}>
              {s.title || s.id}</h1>
            <Pill status={s.archived_at ? 'archived' : s.status} />
          </div>
          <div className="row" style={{ marginTop: 8, flexWrap: 'wrap' }}>
            <CopyId id={s.id} />
            <Chip onClick={() => go(`#/agents/${s.agent_snapshot.id}`)}
                  title="Open this agent">{s.agent_snapshot.name}</Chip>
            {s.sandbox_id && <Chip title="Sandbox this session owns">{s.sandbox_id}</Chip>}
          </div>
        </div>
        <div className="row">
          {s.status === 'running' && (
            <button onClick={async () => { await api.interrupt(id); refresh() }}>Interrupt</button>
          )}
          <FormDialog
            trigger={<button className="ghost">Rename</button>}
            title="Rename session" cta="Save"
            fields={[{ key: 'title', label: 'Name', ph: s.title || 'what this run is for' }]}
            submit={async v => { await api.updateSession(id, { title: v.title || null }) }}
            onDone={refresh} />
          <Actions trigger={<button className="ghost">Actions</button>} items={[
            { label: 'Copy ID', run: () => navigator.clipboard?.writeText(s.id) },
            { label: 'Copy transcript', run: () =>
                navigator.clipboard?.writeText(JSON.stringify(blocks ?? [], null, 2)) },
            { label: 'Archive', disabled: !!s.archived_at || s.status === 'running',
              run: async () => { await api.archive(id); refresh() } },
            { label: 'Delete', danger: true, disabled: s.status === 'running',
              run: async () => { await api.remove(id); go('#/sessions') } },
          ]} />
        </div>
      </div>

      <div className="tiles">
        <Tile v={dur(s.created_at, s.updated_at)} k="Duration"
              title={`Wall-clock from ${stamp(s.created_at)} to ${stamp(s.updated_at)}`} />
        <Tile v={`${num(inTok)} / ${num(outTok)}`} k="Tokens in / out"
              title={`Input ${inTok.toLocaleString()}, output ${outTok.toLocaleString()}`} />
        <Tile v={s.agent_snapshot.name} k={`Agent · v${s.agent_snapshot.version}`}
              title={s.agent_snapshot.model.id} />
        <Tile v={ago(s.updated_at)} k="Last activity" title={stamp(s.updated_at)} />
      </div>

      <div className={`cols${shut ? ' shut' : ''}${side.dragging ? ' dragging' : ''}`}
           style={{ marginTop: 16,
                    gridTemplateColumns: shut ? 'minmax(0,1fr)'
                                              : `minmax(0,1fr) 7px ${side.w}px` }}>
        <div>
          <Transcript blocks={blocks ?? []} agentName={s.agent_snapshot.name}
                      running={s.status === 'running'} onPick={pick}
                      picked={picked} at={at} sideOpen={!shut}
                      toggleSide={() => setSide(shut)} />
          <Composer id={id} locked={s.status === 'terminated' || !!s.archived_at}
                    onSent={refresh} />
        </div>
        {!shut && (
          <div className="resizer" onPointerDown={side.onPointerDown}
               onDoubleClick={() => side.setW(360)}
               role="separator" aria-orientation="vertical"
               aria-label="Resize inspector" title="Drag to resize · double-click to reset" />
        )}
        {!shut && (
          <Inspector s={s} tab={tab} setTab={setTab} picked={picked} events={events}
                     onPick={setPicked} nonce={nonce} close={() => setSide(false)} />
        )}
      </div>
    </>
  )
}
