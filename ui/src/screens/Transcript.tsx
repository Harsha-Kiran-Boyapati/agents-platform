import { useState } from 'react'
import { type Block, clock, initials, num } from '../api'
import { Pill } from '../ui'

type Item = { type: string; id: string; preview: string
              usage?: { input_tokens?: number; output_tokens?: number } }

/** The console prints what a message cost under the message itself, which is
 *  the only place the number means anything. */
const Usage = ({ u }: { u: Item['usage'] }) => u ? (
  <div className="usage" title={`Input ${u.input_tokens ?? 0}, output ${u.output_tokens ?? 0}`}>
    <span>↑ {num(u.input_tokens)}</span><span>↓ {num(u.output_tokens)}</span>
  </div>
) : null

/** Reasoning is collapsed by default, as upstream collapses it behind
 *  "Thought for 1.3s" -- present, but not in the way of the answer. */
function Thinking({ text, onPick }: { text: string; onPick: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="thinking">
      <button className="ghost" onClick={() => setOpen(o => !o)}>
        {open ? '▾' : '▸'} Thought
      </button>
      {open && <div className="out" onClick={onPick}>{text || '(no content)'}</div>}
    </div>
  )
}

/** A tool call and its result are one card: `$ cmd` then the output. The log
 *  holds them as two events (N uses -> N results), so we pair them here. */
function Turn({ b, agentName, onPick }: {
  b: Extract<Block, { kind: 'block' }>; agentName: string; onPick: (id: string) => void
}) {
  const isUser = b.speaker === 'user'
  const out: React.ReactNode[] = []
  let pending: { cmd: string; id: string; usage?: Item['usage'] } | null = null
  const flush = (result?: { text: string; err: boolean }) => {
    if (!pending) return
    const p = pending
    out.push(
      <div key={p.id}>
        <div className={`tool${result?.err ? ' err' : ''}`} onClick={() => onPick(p.id)}
             title="Show this event">
          <div className="cmd">{p.cmd}</div>
          {result && <div className="out">{result.text}</div>}
        </div>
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
      else out.push(<div className={`tool${err ? ' err' : ''}`} key={i.id}>
        <div className="out">{i.preview}</div></div>)
    } else if (i.type === 'agent.thinking') {
      flush()
      out.push(<Thinking key={i.id} text={i.preview} onPick={() => onPick(i.id)} />)
    } else {
      flush()
      out.push(
        <div key={i.id}>
          <div className="say item-ev" title="Show this event"
               onClick={() => onPick(i.id)}>{i.preview}</div>
          <Usage u={i.usage} />
        </div>)
    }
  }
  flush()
  const first = b.items[0]?.id
  return (
    <div className={`turn ${b.speaker}`}>
      <div className="who">
        <span className="avatar">{isUser ? 'U' : initials(agentName)}</span>
        {isUser ? 'You' : agentName}
        <span className="at">{clock(b.at)}</span>
      </div>
      {first && <button className="peek" onClick={() => onPick(first)}>Select event</button>}
      {out}
    </div>
  )
}

export function Transcript({ blocks, agentName, running, onPick }: {
  blocks: Block[]; agentName: string; running: boolean; onPick: (id: string) => void
}) {
  if (!blocks.length && !running)
    return <div className="thread"><div className="empty">
      Nothing yet — send the agent a message below.</div></div>
  return (
    <div className="thread">
      {blocks.map((b, i) => {
        if (b.kind === 'gap')
          return <div className="gap" key={i}><span>{Math.round(b.seconds)}s later</span></div>
        if (b.kind === 'error')
          return <div className="errbox" key={i}><b>Error</b>{b.preview}</div>
        if (b.kind === 'terminated')
          return <div className="ended" key={i}>Session terminated</div>
        if (b.kind === 'queued')
          return <div className="turn user" key={i}>
            <div className="who"><span className="avatar">U</span>You
              <Pill status="queued">queued</Pill></div>
            <div className="say">{b.preview}</div>
          </div>
        return <Turn b={b} agentName={agentName} onPick={onPick} key={i} />
      })}
      {running && <div className="working"><Pill status="running">Working…</Pill></div>}
    </div>
  )
}
