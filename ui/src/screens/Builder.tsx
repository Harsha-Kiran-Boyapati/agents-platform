import { useCallback, useState } from 'react'
import { type Block, ago, api } from '../api'
import { go, useLoad, useSessionStream } from '../hooks'
import { Prose } from '../prose'
import { Empty } from '../ui'
import { Preview } from './SessionDetail'

/** The product screen for any agent that serves what it builds (a `session`
 *  sandbox with a port). Not Builder code: it reads the same session the
 *  console does and hides the machinery the console exists to show.
 *
 *    #/build/<agent>             landing: what do you want to build, recent apps
 *    #/build/<agent>/<session>   chat on the left, the running app on the right
 */
export function Builder({ agentId, sessionId }: { agentId: string; sessionId?: string }) {
  return sessionId ? <Build agentId={agentId} id={sessionId} /> : <Landing agentId={agentId} />
}

function Top({ agentId, name, title, right }: {
  agentId: string; name: string; title?: string | null; right?: React.ReactNode
}) {
  return (
    <header className="btop">
      <a href="#/" className="mark" title="Home">P</a>
      <a href={`#/build/${agentId}`} className="bname">{name}</a>
      {title && <span className="btitle">/ {title}</span>}
      <span className="sp" />
      {right}
    </header>
  )
}

function Landing({ agentId }: { agentId: string }) {
  const { value: agent } = useLoad(() => api.agent(agentId), [agentId])
  const { value: sessions } = useLoad(() => api.sessions(agentId), [agentId])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const name = agent?.metadata?.product || agent?.name || ''

  const start = async () => {
    const t = text.trim(); if (!t || busy) return
    setBusy(true); setError(null)
    try {
      const s = await api.createSession({ agent: agentId, title: t.slice(0, 60) })
      await api.send(s.id, t)
      go(`#/build/${agentId}/${s.id}`)
    } catch (e) {
      setError(String(e).slice(0, 200)); setBusy(false)
    }
  }
  const recent = (sessions ?? []).filter(s => !s.archived_at)
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 8)

  return (
    <div className="builder">
      <Top agentId={agentId} name={name}
           right={<a href={`#/agents/${agentId}`} className="blink">View in console</a>} />
      <div className="bland">
        <h1>What do you want to build?</h1>
        <p className="lede">{agent?.metadata?.blurb || 'Describe an app. It is built in a sandbox while you watch.'}</p>
        <div className="composer big">
          <textarea rows={3} value={text} autoFocus disabled={busy}
                    placeholder="A team lunch poll where anyone can add a place and vote once"
                    onChange={e => setText(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void start() }
                    }} />
          <button className="send" disabled={busy || !text.trim()} onClick={start}
                  aria-label="Build">{busy ? '…' : '↑'}</button>
        </div>
        {error && <p className="err">{error}</p>}
        {recent.length > 0 && <>
          <h2>Your apps</h2>
          <div className="recent">
            {recent.map(s => (
              <a key={s.id} href={`#/build/${agentId}/${s.id}`}>
                <b>{s.title || s.id}</b><span>{ago(s.updated_at)}</span>
              </a>
            ))}
          </div>
        </>}
      </div>
    </div>
  )
}

/** One line for a tool call, in words a user reads. The console shows the raw
 *  call; this is the same event, said plainly. */
function step(preview: string): string {
  const [name, ...rest] = preview.split(' ')
  const args = rest.join(' ')
  const path = args.match(/"path":\s*"([^"]+)"/)?.[1]
  const cmd = args.match(/"command":\s*"((?:[^"\\]|\\.)*)/)?.[1]?.replace(/\\n.*/s, '')
  if (name === 'write_file') return `Wrote ${path ?? 'a file'}`
  if (name === 'edit_file') return `Edited ${path ?? 'a file'}`
  if (name === 'restart_preview') return 'Restarted the preview'
  if (name === 'bash') {
    if (cmd?.includes('vite build')) return 'Checked the build'
    if (cmd?.includes('curl')) return 'Tested the API'
    if (cmd?.includes('npm install')) return 'Installed packages'
    return `Ran ${(cmd ?? '').replace(/^cd app && /, '').slice(0, 48)}`
  }
  return name
}

function Chat({ blocks, running }: { blocks: Block[]; running: boolean }) {
  const out: React.ReactNode[] = []
  for (const [k, b] of blocks.entries()) {
    if (b.kind === 'error') { out.push(<div key={k} className="errbox">{b.preview}</div>); continue }
    if (b.kind === 'queued') { out.push(<div key={k} className="bmsg me">{b.preview}</div>); continue }
    if (b.kind !== 'block') continue
    let steps: { text: string; err: boolean }[] = []
    const flush = (key: string) => {
      if (steps.length) out.push(
        <ul key={key} className="bsteps">
          {steps.map((s, i) => <li key={i} className={s.err ? 'err' : ''}>{s.err ? '✕' : '✓'} {s.text}</li>)}
        </ul>)
      steps = []
    }
    for (const i of b.items) {
      if (i.type === 'user.message') { flush(i.id + 's'); out.push(<div key={i.id} className="bmsg me">{i.preview}</div>) }
      else if (i.type === 'agent.message') { flush(i.id + 's'); out.push(<div key={i.id} className="bmsg"><Prose text={i.preview} /></div>) }
      else if (i.type === 'agent.tool_use') steps.push({ text: step(i.preview), err: false })
      else if (i.type === 'agent.tool_result' && i.preview.startsWith('error: ') && steps.length)
        steps[steps.length - 1].err = true
    }
    flush(`${k}-end`)
  }
  if (running) out.push(<div key="working" className="bworking">Building…</div>)
  return <>{out}</>
}

function Build({ agentId, id }: { agentId: string; id: string }) {
  const [nonce, bump] = useState(0)
  const refresh = useCallback(() => bump(n => n + 1), [])
  const { value: s } = useLoad(() => api.session(id), [id, nonce])
  const { value: blocks } = useLoad(() => api.transcript(id), [id, nonce])
  const { value: p } = useLoad(() => api.preview(id).catch(() => null), [id, nonce])
  const [text, setText] = useState('')
  const done = s?.status === 'terminated' || !!s?.archived_at
  useSessionStream(id, refresh, done)
  if (!s) return <Empty>Loading…</Empty>
  const running = s.status === 'running'

  const send = async () => {
    const t = text.trim(); if (!t || running) return
    setText('')
    try { await api.send(id, t); refresh() } catch { setText(t) }
  }

  return (
    <div className="builder">
      <Top agentId={agentId} name={s.agent_snapshot.metadata?.product || s.agent_snapshot.name}
           title={s.title}
           right={<>
             {p?.url && <a href={p.url} target="_blank" rel="noreferrer" className="blink">Open app</a>}
             <a href={`#/sessions/${id}`} className="blink">View in console</a>
           </>} />
      <div className="bbody">
        <div className="bchat">
          <div className="bscroll"><Chat blocks={blocks ?? []} running={running} /></div>
          {done ? <div className="locked">This app's session has ended.</div> : (
            <div className="composer">
              <textarea rows={1} value={text} placeholder={running ? 'Building…' : 'Ask for a change'}
                        onChange={e => setText(e.target.value)}
                        onKeyDown={e => {
                          if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send() }
                        }} />
              {running
                ? <button className="send" onClick={async () => { await api.interrupt(id); refresh() }}
                          aria-label="Stop" title="Stop">■</button>
                : <button className="send" disabled={!text.trim()} onClick={send} aria-label="Send">↑</button>}
            </div>
          )}
        </div>
        <div className="bpreview">
          <Preview id={id} nonce={nonce} running={running} />
        </div>
      </div>
    </div>
  )
}
