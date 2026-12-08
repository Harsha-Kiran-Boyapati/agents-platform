import { useCallback, useState } from 'react'
import { type Ev, ago, api, dur, num, stamp } from '../api'
import { go, useLoad, useResizable, useSessionStream } from '../hooks'
import { IClock, ITimer, ITokens } from '../icons'
import { Actions, Chip, Crumbs, Empty, FormDialog, Pill, Stat } from '../ui'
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

/** The app a `session`-lifecycle agent serves (ADR-0015). Vite's hot reload
 *  updates the frame while the agent edits; the frame is also reloaded when a
 *  turn ends, in case the agent restarted the server. */
export function Preview({ id, nonce, running, toInspector }: {
  id: string; nonce: number; running: boolean; toInspector?: () => void
}) {
  const { value: p } = useLoad(() => api.preview(id), [id, nonce])
  const [reload, setReload] = useState(0)
  const [was, setWas] = useState(running)
  if (was !== running) { setWas(running); if (!running) setReload(n => n + 1) }
  return (
    <div className="side" style={{ display: 'flex', flexDirection: 'column', minHeight: 520 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 8 }}>
        <strong>Preview</strong>
        {p?.url && <a className="mono" href={p.url} target="_blank" rel="noreferrer"
                      style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                               fontSize: 12 }}>{p.url}</a>}
        <span className="sp" style={{ flex: 1 }} />
        {p?.url && <button className="ghost" onClick={() => setReload(n => n + 1)}>Reload</button>}
        {toInspector && <button className="ghost" onClick={toInspector}>Inspector</button>}
      </div>
      {p?.url
        ? <iframe key={`${p.url}#${reload}`} src={p.url} title="App preview"
                  style={{ flex: 1, width: '100%', border: '1px solid var(--line, #ddd)',
                           borderRadius: 8, background: '#fff' }} />
        : <Empty>{running ? 'Starting the sandbox…' : 'Nothing to preview yet. Describe an app to build.'}</Empty>}
    </div>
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
  const side = useResizable('side-w', 360, 260, 1200)
  const [inspect, setInspect] = useState(false)

  useSessionStream(id, refresh, s?.status === 'terminated' || !!s?.archived_at)

  if (!s) return <Empty>Loading…</Empty>
  const pick = (evId: string) => { setTab('events'); setPicked(evId); setInspect(true) }
  const setSide = (open: boolean) => {
    setShut(!open)
    try { localStorage.setItem('side-shut', open ? '0' : '1') } catch { /* private mode */ }
  }
  // the transcript has no timestamps of its own; the event log does
  const at: Record<string, number> = {}
  for (const e of (events ?? []) as Ev[])
    if (e.processed_at) at[e.id] = new Date(e.processed_at).getTime()
  const inTok = s.usage.input_tokens ?? 0, outTok = s.usage.output_tokens ?? 0
  const serves = s.agent_snapshot.sandbox?.lifecycle === 'session' && !!s.agent_snapshot.sandbox?.port

  return (
    <>
      <Crumbs trail={[['Sessions', '#/sessions'], [s.id, null]]} />

      {/* One line, as the console has it. The old three-row header -- title,
          then id and chips, then a row of tile boxes -- spent ~80px of the
          transcript's height restating things the line below already says. */}
      <div className="shead">
        <h1 className={s.title ? '' : 'mono'}>{s.title || s.id}</h1>
        <Pill status={s.archived_at ? 'archived' : s.status} />
        <Chip onClick={() => go(`#/agents/${s.agent_snapshot.id}`)}
              title={`${s.agent_snapshot.model.id} · v${s.agent_snapshot.version}`}>
          {s.agent_snapshot.name}</Chip>

        <Stat icon={<ITimer />} v={dur(s.created_at, s.updated_at)}
              title={`Wall-clock from ${stamp(s.created_at)} to ${stamp(s.updated_at)}`} />
        <Stat icon={<ITokens />} v={`${num(inTok)} / ${num(outTok)}`}
              title={`Input ${inTok.toLocaleString()}, output ${outTok.toLocaleString()}`} />
        <Stat icon={<IClock />} v={ago(s.updated_at)} title={stamp(s.updated_at)} />

        <span className="sp" />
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
        {!shut && serves && !inspect && (
          <Preview id={id} nonce={nonce} running={s.status === 'running'}
                   toInspector={() => setInspect(true)} />
        )}
        {!shut && (!serves || inspect) && (
          <div>
            {serves && <button className="ghost" style={{ marginBottom: 8 }}
                               onClick={() => setInspect(false)}>← Preview</button>}
            <Inspector s={s} tab={tab} setTab={setTab} picked={picked} events={events}
                       onPick={setPicked} nonce={nonce} close={() => setSide(false)} />
          </div>
        )}
      </div>
    </>
  )
}
