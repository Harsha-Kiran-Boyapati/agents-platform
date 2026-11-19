import { useEffect, useRef, useState } from 'react'
import { type Block, clock, num } from '../api'
import { IPanel } from '../icons'
import { Prose } from '../prose'

type Item = { type: string; id: string; preview: string
              usage?: { input_tokens?: number; output_tokens?: number } }

/** ms between two events, rendered the way the console does it: `356ms`, `1.8s`. */
const span = (a?: number, b?: number) => {
  if (a == null || b == null) return null
  const ms = b - a
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`
}

const Usage = ({ u }: { u: Item['usage'] }) => u ? (
  <div className="usage" title={`Input ${u.input_tokens ?? 0}, output ${u.output_tokens ?? 0}`}>
    <span>↑ {num(u.input_tokens)}</span><span>↓ {num(u.output_tokens)}</span>
  </div>
) : null

/**
 * A tool call is one line until you ask for more: name, the command, and how
 * long it took. The old full-width card with a black output band gave a
 * one-line `echo` the same weight as the answer it was serving.
 */
function Tool({ name, cmd, out, err, took, open, onToggle, onPick, sel }: {
  name: string; cmd: string; out?: string; err?: boolean; took: string | null
  open: boolean; onToggle: () => void; onPick: () => void; sel: boolean
}) {
  return (
    <div className={`toolline${err ? ' err' : ''}${sel ? ' sel' : ''}`}>
      <button className="head" onClick={onToggle}
              title={open ? 'Hide output' : 'Show output'}>
        <span className="tw">{out !== undefined ? (open ? '▾' : '▸') : '·'}</span>
        <span className="nm">{name}</span>
        <span className="cmd">{cmd}</span>
        {took && <span className="took">{took}</span>}
      </button>
      {open && out !== undefined && (
        <div className="out" onClick={onPick} title="Show this event">
          {out || <span className="dim">(no output)</span>}
        </div>
      )}
    </div>
  )
}

function Thinking({ text, took }: { text: string; took: string | null }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="toolline think">
      <button className="head" onClick={() => setOpen(o => !o)}>
        <span className="tw">{open ? '▾' : '▸'}</span>
        <span className="nm">Thought{took ? ` for ${took}` : ''}</span>
      </button>
      {open && <div className="out">{text || '(no content)'}</div>}
    </div>
  )
}

function Turn({ b, agentName, onPick, hit, picked, at }: {
  b: Extract<Block, { kind: 'block' }>; agentName: string
  onPick: (id: string) => void; hit: (s: string) => boolean
  picked: string | null; at: Record<string, number>
}) {
  const isUser = b.speaker === 'user'
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const out: React.ReactNode[] = []
  let pending: { name: string; cmd: string; id: string; usage?: Item['usage'] } | null = null

  const flush = (res?: { text: string; err: boolean; id: string }) => {
    if (!pending) return
    const p = pending
    out.push(
      <div key={p.id}>
        <Tool name={p.name} cmd={p.cmd} out={res?.text} err={res?.err}
              took={span(at[p.id], res ? at[res.id] : undefined)}
              open={!!open[p.id]} sel={picked === p.id || (!!res && picked === res.id)}
              onToggle={() => setOpen(o => ({ ...o, [p.id]: !o[p.id] }))}
              onPick={() => onPick(res ? res.id : p.id)} />
        <Usage u={p.usage} />
      </div>)
    pending = null
  }

  for (const i of b.items as Item[]) {
    if (i.type === 'agent.tool_use') {
      flush()
      const m = i.preview.match(/^(\S+)\s+(.*)$/s)
      const args = m ? m[2] : i.preview
      const cmd = args.match(/"command":\s*"((?:[^"\\]|\\.)*)"/)
      pending = { name: m ? m[1] : 'tool',
                  cmd: cmd ? cmd[1].replace(/\\"/g, '"') : args, id: i.id, usage: i.usage }
    } else if (i.type === 'agent.tool_result') {
      const err = i.preview.startsWith('error: ')
      if (pending) flush({ text: err ? i.preview.slice(7) : i.preview, err, id: i.id })
      else out.push(
        <div className={`toolline${err ? ' err' : ''}`} key={i.id}>
          <div className="out">{i.preview}</div></div>)
    } else if (i.type === 'agent.thinking') {
      flush(); out.push(<Thinking key={i.id} text={i.preview} took={null} />)
    } else {
      flush()
      out.push(
        <div key={i.id}
             className={`card say${hit(i.preview) ? ' hit' : ''}${picked === i.id ? ' sel' : ''}`}
             onClick={() => onPick(i.id)} title="Show this event">
          <Prose text={i.preview} />
          <Usage u={i.usage} />
        </div>)
    }
  }
  flush()

  return (
    <div className={`turn ${b.speaker}`}>
      <div className="speaker">
        <span className={`who-pill ${isUser ? 'user' : 'agent'}`}>
          {isUser ? 'User' : agentName}</span>
        <span className="at">{clock(b.at)}</span>
      </div>
      {out}
    </div>
  )
}

/** Flatten to something a person can paste into an issue. */
function asText(blocks: Block[], agentName: string): string {
  const out: string[] = []
  for (const b of blocks) {
    if (b.kind === 'gap') { out.push(`--- ${Math.round(b.seconds)}s later ---`); continue }
    if (b.kind === 'error') { out.push(`!! error: ${b.preview}`); continue }
    if (b.kind === 'terminated') { out.push('--- session terminated ---'); continue }
    if (b.kind === 'interrupted') { out.push('--- interrupted ---'); continue }
    if (b.kind === 'queued') { out.push(`[queued] ${b.preview}`); continue }
    out.push(`${b.speaker === 'user' ? 'User' : agentName}  ${clock(b.at)}`)
    for (const i of b.items) {
      const tag = i.type === 'agent.tool_use' ? '$ '
        : i.type === 'agent.tool_result' ? '> '
        : i.type === 'agent.thinking' ? '(thinking) ' : ''
      out.push(i.preview.split('\n').map(l => '  ' + tag + l).join('\n'))
    }
    out.push('')
  }
  return out.join('\n')
}

const SCALES = [0.85, 1, 1.15, 1.3]

export function Transcript({ blocks, agentName, running, onPick, picked, at,
                            sideOpen, toggleSide }: {
  blocks: Block[]; agentName: string; running: boolean
  onPick: (id: string) => void; picked: string | null; at: Record<string, number>
  sideOpen: boolean; toggleSide: () => void
}) {
  const [q, setQ] = useState('')
  const [scale, setScale] = useState(() => Number(localStorage.getItem('tscale')) || 1)
  const [copied, setCopied] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)
  const [atEnd, setAtEnd] = useState(true)
  const setZoom = (s: number) => {
    setScale(s); try { localStorage.setItem('tscale', String(s)) } catch { /* private mode */ }
  }

  useEffect(() => {
    if (atEnd) endRef.current?.scrollIntoView({ block: 'nearest' })
  }, [blocks.length, running, atEnd])

  const needle = q.trim().toLowerCase()
  const hit = (s: string) => !!needle && s.toLowerCase().includes(needle)
  const matches = needle
    ? blocks.filter(b => b.kind === 'block' && b.items.some(i => hit(i.preview))).length : 0

  if (!blocks.length && !running)
    return <div className="thread"><div className="empty">
      Nothing yet — send the agent a message below.</div></div>

  return (
    <div className="threadwrap">
      <div className="tfind">
        <input value={q} onChange={e => setQ(e.target.value)}
               placeholder="Find in transcript" />
        {needle && <span className="n">{matches} block{matches === 1 ? '' : 's'}</span>}
        <span className="sp" />
        <span className="zoom">
          <button title="Smaller" disabled={scale <= SCALES[0]}
                  onClick={() => setZoom(SCALES[Math.max(0, SCALES.indexOf(scale) - 1)])}>−</button>
          <span className="x">{scale.toFixed(2)}×</span>
          <button title="Larger" disabled={scale >= SCALES[SCALES.length - 1]}
                  onClick={() => setZoom(SCALES[Math.min(SCALES.length - 1,
                    SCALES.indexOf(scale) + 1)])}>+</button>
        </span>
        <button className="ghost" title="Copy the transcript as text"
                onClick={() => {
                  navigator.clipboard?.writeText(asText(blocks, agentName))
                  setCopied(true); setTimeout(() => setCopied(false), 1200)
                }}>{copied ? 'Copied' : 'Copy'}</button>
        <button className="ghost" title="Download the transcript as text"
                onClick={() => {
                  const url = URL.createObjectURL(
                    new Blob([asText(blocks, agentName)], { type: 'text/plain' }))
                  const a = document.createElement('a')
                  a.href = url; a.download = 'transcript.txt'; a.click()
                  URL.revokeObjectURL(url)
                }}>Download</button>
        {/* reopening lives here, next to the other transcript controls, rather
            than as a stub where the panel used to be */}
        <button className={`ghost icon${sideOpen ? ' on' : ''}`} onClick={toggleSide}
                title="Inspector" aria-label="Inspector"
                aria-pressed={sideOpen}><IPanel /></button>
      </div>

      <div className="thread" style={{ ['--tscale' as string]: scale }}
           onScroll={e => {
             const el = e.currentTarget
             setAtEnd(el.scrollHeight - el.scrollTop - el.clientHeight < 40)
           }}>
        {blocks.map((b, i) => {
          if (b.kind === 'gap')
            return <div className="gap" key={i}><span>{Math.round(b.seconds)}s later</span></div>
          if (b.kind === 'error')
            return <div className="errbox" key={i}><b>Error</b>{b.preview}</div>
          if (b.kind === 'terminated')
            return <div className="ended" key={i}>Session terminated</div>
          if (b.kind === 'interrupted')
            return <div className="gap" key={i}><span>Interrupted</span></div>
          if (b.kind === 'queued')
            return (
              <div className="turn user" key={i}>
                <div className="speaker">
                  <span className="who-pill user">User</span>
                  <span className="pill queued">queued</span>
                </div>
                <div className="card say"><Prose text={b.preview} /></div>
              </div>)
          return <Turn b={b} agentName={agentName} onPick={onPick} hit={hit}
                       picked={picked} at={at} key={i} />
        })}
        {running && (
          <div className="turn agent">
            <div className="speaker"><span className="who-pill agent">{agentName}</span></div>
            <div className="card working"><span className="blip" />Working…</div>
          </div>)}
        <div ref={endRef} />
      </div>

      {!atEnd && (
        <button className="tobottom" title="Jump to the latest"
                onClick={() => { setAtEnd(true); endRef.current?.scrollIntoView() }}>↓</button>
      )}
    </div>
  )
}
