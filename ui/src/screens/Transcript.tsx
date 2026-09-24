import { useEffect, useRef, useState } from 'react'
import { type Block, clock, num } from '../api'
import { Prose } from '../prose'

type Item = { type: string; id: string; preview: string
              usage?: { input_tokens?: number; output_tokens?: number } }

/** The console labels a speaker with a small bordered pill, tinted per agent,
 *  rather than an avatar. At a glance you read names, not initials. */
const Speaker = ({ who, at, kind }: { who: string; at: string; kind: string }) => (
  <div className="speaker">
    <span className={`who-pill ${kind}`}>{who}</span>
    <span className="at">{clock(at)}</span>
  </div>
)

const Usage = ({ u }: { u: Item['usage'] }) => u ? (
  <div className="usage" title={`Input ${u.input_tokens ?? 0}, output ${u.output_tokens ?? 0}`}>
    <span>↑ {num(u.input_tokens)}</span><span>↓ {num(u.output_tokens)}</span>
  </div>
) : null

function Thinking({ text }: { text: string }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="thinking">
      <button onClick={() => setOpen(o => !o)}>Thought{open ? '' : '…'}</button>
      {open && <div className="thought">{text || '(no content)'}</div>}
    </div>
  )
}

/** A tool call and its result are one card: the command, then what it printed.
 *  The log holds them as two events (N uses -> N results), so we pair here. */
function Turn({ b, agentName, onPick, hit }: {
  b: Extract<Block, { kind: 'block' }>; agentName: string
  onPick: (id: string) => void; hit: (s: string) => boolean
}) {
  const isUser = b.speaker === 'user'
  const out: React.ReactNode[] = []
  let pending: { cmd: string; id: string; usage?: Item['usage'] } | null = null

  const flush = (result?: { text: string; err: boolean }) => {
    if (!pending) return
    const p = pending
    out.push(
      <div className="card tool" key={p.id} onClick={() => onPick(p.id)}
           title="Show this event">
        <div className="cmd"><span className="sigil">$</span>{p.cmd}</div>
        {result && <div className="out">{result.text}</div>}
        <Usage u={p.usage} />
      </div>)
    pending = null
  }

  for (const i of b.items as Item[]) {
    if (i.type === 'agent.tool_use') {
      flush()
      const m = i.preview.match(/"command":\s*"((?:[^"\\]|\\.)*)"/)
      pending = { cmd: m ? m[1] : i.preview, id: i.id, usage: i.usage }
    } else if (i.type === 'agent.tool_result') {
      const err = i.preview.startsWith('error: ')
      if (pending) flush({ text: err ? i.preview.slice(7) : i.preview, err })
      else out.push(
        <div className={`card tool${err ? ' err' : ''}`} key={i.id}>
          <div className="out">{i.preview}</div></div>)
    } else if (i.type === 'agent.thinking') {
      flush(); out.push(<Thinking key={i.id} text={i.preview} />)
    } else {
      flush()
      out.push(
        <div className={`card say${hit(i.preview) ? ' hit' : ''}`} key={i.id}
             onClick={() => onPick(i.id)} title="Show this event">
          <Prose text={i.preview} />
          <Usage u={i.usage} />
        </div>)
    }
  }
  flush()

  return (
    <div className={`turn ${b.speaker}`}>
      <Speaker who={isUser ? 'User' : agentName} at={b.at}
               kind={isUser ? 'user' : 'agent'} />
      {out}
    </div>
  )
}

export function Transcript({ blocks, agentName, running, onPick }: {
  blocks: Block[]; agentName: string; running: boolean; onPick: (id: string) => void
}) {
  const [q, setQ] = useState('')
  const endRef = useRef<HTMLDivElement>(null)
  const boxRef = useRef<HTMLDivElement>(null)
  const [atEnd, setAtEnd] = useState(true)

  // follow the tail only when already there, so reading scrollback is not
  // yanked away every time an event lands
  useEffect(() => {
    if (atEnd) endRef.current?.scrollIntoView({ block: 'nearest' })
  }, [blocks.length, running, atEnd])

  const needle = q.trim().toLowerCase()
  const hit = (s: string) => !!needle && s.toLowerCase().includes(needle)
  const matches = needle
    ? blocks.filter(b => b.kind === 'block' &&
        b.items.some(i => hit(i.preview))).length
    : 0

  if (!blocks.length && !running)
    return <div className="thread"><div className="empty">
      Nothing yet — send the agent a message below.</div></div>

  return (
    <div className="threadwrap">
      <div className="tfind">
        <input value={q} onChange={e => setQ(e.target.value)}
               placeholder="Find in transcript" />
        {needle && <span className="n">{matches} block{matches === 1 ? '' : 's'}</span>}
      </div>

      <div className="thread" ref={boxRef} onScroll={e => {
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
          if (b.kind === 'queued')
            return (
              <div className="turn user" key={i}>
                <div className="speaker">
                  <span className="who-pill user">User</span>
                  <span className="pill queued">queued</span>
                </div>
                <div className="card say"><Prose text={b.preview} /></div>
              </div>)
          return <Turn b={b} agentName={agentName} onPick={onPick} hit={hit} key={i} />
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
