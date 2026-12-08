import { useCallback, useEffect, useRef, useState } from 'react'
import { type Block, type Checkpoint, ago, api } from '../api'
import { useLoad, useSessionStream } from '../hooks'
import { navigate } from '../nav'
import { Prose } from '../prose'
import { useSession } from '../session'
import { SignInButton } from './SignInButton'
import '../builder.css'

/** The product screen for any agent that serves what it builds (a `session`
 *  sandbox with a port), found by its `slug` metadata. Not Builder code: it
 *  reads the same session the console does and hides the machinery the console
 *  exists to show.
 *
 *  The layout and the words follow Lovable's editor (apps/builder/DESIGN.md §4
 *  lists each term and where it comes from):
 *
 *    /builder            dashboard: a prompt box, then your projects
 *    /builder/<project>  editor: chat panel on the left, preview on the right
 */
/** A project is a platform session; the address shows it as a project id. */
const projectId = (sessionId: string) => sessionId.replace(/^sesn_/, 'proj_')
const sessionIdOf = (project: string) => project.replace(/^proj_/, 'sesn_')

export function Builder({ sessionId: project }: { sessionId?: string }) {
  return project ? <Project id={sessionIdOf(project)} /> : <Dashboard />
}

/** A link that stays in the app. Modified clicks keep their browser meaning. */
function L({ to, className, title, children }: {
  to: string; className?: string; title?: string; children: React.ReactNode
}) {
  return (
    <a href={to} className={className} title={title}
       onClick={e => {
         if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return
         e.preventDefault(); navigate(to)
       }}>{children}</a>
  )
}

const Icon = ({ d }: { d: string }) => <svg viewBox="0 0 24 24"><path d={d} /></svg>
const IRefresh = () => <Icon d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7" />
const IOut = () => <Icon d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
const IDesk = () => <Icon d="M3 5h18v11H3zM8 20h8M12 16v4" />
const ITablet = () => <Icon d="M3 4h18a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zM12 17h.01" />
const IPhone = () => <Icon d="M7 3h10a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM11 18h2" />
const IEye = () => <Icon d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z" />
const IPanelR = () => <Icon d="M3 5h18v14H3zM15 5v14" />
const IUp = () => <Icon d="M12 19V5M5 12l7-7 7 7" />
const IStop = () => <svg viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" /></svg>
const ICheck = () => <Icon d="M5 12l5 5 9-10" />
const IHistory = () => <Icon d="M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 8v5l3 2" />
const ICross = () => <Icon d="M6 6l12 12M18 6L6 18" />

// Example prompts that fill the box: a demo should never open on a blank field.
const IDEAS: [string, string][] = [
  ['Team lunch poll', 'A team lunch poll: anyone can add a restaurant and vote for one, one vote per browser, with live counts sorted highest first.'],
  ['Expense splitter', 'An expense splitter for a group trip: add people, add who paid what, and show who owes whom to settle up.'],
  ['Habit tracker', 'A habit tracker: add habits, tick them off each day, and show the current streak for each habit.'],
  ['Shared reading list', 'A shared reading list: add a book with title and author, mark it read, and see who added it.'],
]

const TINTS = ['#ffe3d4', '#e4dcff', '#d7ecff', '#d8f3e3', '#fde7f3', '#fff0c9']
const tint = (id: string) => TINTS[[...id].reduce((a, c) => a + c.charCodeAt(0), 0) % TINTS.length]

// ---- dashboard ------------------------------------------------------------

function Dashboard() {
  // the product is the newest agent registered with slug "builder"; the list is
  // public, so the page works before anyone signs in
  const { value: products } = useLoad(() => api.products(), [])
  const agent = (products ?? []).find(p => p.slug === 'builder')
  const { authed, signIn } = useSession()
  const { value: sessions } = useLoad(
    () => agent && authed ? api.sessions(agent.id) : Promise.resolve([]), [agent?.id, authed])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const start = async () => {
    const t = text.trim(); if (!t || busy || !agent) return
    if (!authed) { signIn(); return }      // building is a person's own: ask who they are
    setBusy(true); setError(null)
    try {
      const s = await api.createSession({ agent: agent.id, title: t.slice(0, 60) })
      await api.send(s.id, t)
      navigate(`/builder/${projectId(s.id)}`)
    } catch (e) {
      setError(String(e).slice(0, 200)); setBusy(false)
    }
  }
  const projects = (sessions ?? []).filter(s => !s.archived_at)
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 12)

  return (
    <div className="builder land">
      <header className="btop flat">
        <a href="/" className="mark" title="Home">P</a>
        <span className="bname">{agent?.product ?? 'Builder'}</span>
        <span className="sp" />
        <a href="/" className="btn">Home</a>
        <a href={authed ? '/#/platform/sessions' : '/#/platform/agents'} className="btn">Platform</a>
        <SignInButton />
      </header>
      <div className="bland">
        <h1>What do you want to build?</h1>
        <p className="lede">{agent?.blurb || 'Describe an app. It is built in a sandbox while you watch.'}</p>
        {products && !agent ? (
          <p className="err">Builder is not registered on this platform yet. Run apps/builder/create_agent.py.</p>
        ) : <>
          <div className="prompt">
            <textarea rows={3} value={text} autoFocus disabled={busy}
                      placeholder="Ask Builder to create a small web app that…"
                      onChange={e => setText(e.target.value)}
                      onKeyDown={e => {
                        if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void start() }
                      }} />
            <div className="row">
              <button className="go" disabled={busy || !text.trim()} onClick={start} aria-label="Send">
                <IUp />
              </button>
            </div>
          </div>
          <p className="note">Projects here are public: anyone with the link can see what you build.</p>
          {error && <p className="err">{error}</p>}
          <div className="chips">
            {IDEAS.map(([label, prompt]) => (
              <button key={label} className="chip" onClick={() => setText(prompt)}>{label}</button>
            ))}
          </div>
        </>}
        {projects.length > 0 && <>
          <h2>Your projects</h2>
          <div className="apps">
            {projects.map(s => (
              <L key={s.id} className="app" to={`/builder/${projectId(s.id)}`}>
                <div className="thumb" style={{ background: tint(s.id) }}>
                  {(s.title || '?').replace(/[^A-Za-z0-9]/g, '').charAt(0).toUpperCase() || '?'}
                </div>
                <div className="meta"><b>{s.title || s.id}</b><span>Edited {ago(s.updated_at)}</span></div>
              </L>
            ))}
          </div>
        </>}
      </div>
    </div>
  )
}

// ---- history --------------------------------------------------------------

/** The versions of a project's files, one per turn that changed them. Reverting
 *  puts the files back in the running sandbox; the project then carries on from
 *  there, and the revert is itself a new version, so nothing is lost. */
function History({ id, canEdit, running, onRestored, onClose }: {
  id: string; canEdit: boolean; running: boolean; onRestored: () => void; onClose: () => void
}) {
  const { value: versions, reload } = useLoad(() => api.checkpoints(id).catch(() => [] as Checkpoint[]), [id])
  const [busy, setBusy] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const revert = async (v: Checkpoint) => {
    setBusy(v.seq); setError(null)
    try { await api.restoreCheckpoint(id, v.seq); reload(); onRestored() }
    catch (e) {
      // the server's message is the useful part: "the sandbox has stopped; send a message..."
      const m = String(e).match(/"error":\s*"([^"]+)"/)
      setError(m ? m[1] : String(e).slice(0, 160))
    }
    setBusy(null)
  }
  return (
    <aside className="bhist">
      <div className="hhead"><b>History</b><span className="sp" />
        <button className="btn icon" onClick={onClose} aria-label="Close history"><ICross /></button></div>
      {error && <p className="errbox">{error}</p>}
      {!versions ? <p className="hnone">Loading…</p>
        : !versions.length ? <p className="hnone">No versions yet. One is saved after each change.</p>
        : <ul>{versions.map((v, i) => (
            <li key={v.id}>
              <div className="hrow">
                <b>{i === 0 ? 'Latest' : `Version ${v.seq}`}</b>
                <span className="hwhen">{ago(v.created_at)}</span>
              </div>
              <div className="hlabel">{v.label || 'Untitled change'}</div>
              <div className="hacts">
                <a className="btn" href={`/v1/sessions/${id}/checkpoints/${v.seq}/download`}>Download</a>
                {canEdit && i > 0 && (
                  <button className="btn" disabled={running || busy !== null}
                          title={running ? 'Wait for the build to finish' : undefined}
                          onClick={() => revert(v)}>{busy === v.seq ? 'Reverting…' : 'Revert to this version'}</button>)}
              </div>
            </li>))}</ul>}
    </aside>
  )
}

// ---- editor ---------------------------------------------------------------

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
          {steps.map((s, i) => (
            <li key={i} className={s.err ? 'err' : ''}>
              {s.err ? <ICross /> : <ICheck />}<span>{s.err ? `${s.text} (failed)` : s.text}</span>
            </li>
          ))}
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
  if (running) out.push(<div key="working" className="bworking"><i />Building…</div>)
  return <>{out}</>
}

/** Click to rename, as in Lovable's top bar; Enter saves, Escape cancels. */
function ProjectName({ id, title, onSaved }: { id: string; title: string; onSaved: () => void }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(title)
  const save = async () => {
    setEditing(false)
    const t = draft.trim()
    if (t && t !== title) { await api.updateSession(id, { title: t }); onSaved() }
  }
  if (!editing)
    return <button className="pname" title="Rename project"
                   onClick={() => { setDraft(title); setEditing(true) }}>{title}</button>
  return <input className="pname" autoFocus value={draft} onChange={e => setDraft(e.target.value)}
                onBlur={save}
                onKeyDown={e => {
                  if (e.key === 'Enter') void save()
                  if (e.key === 'Escape') setEditing(false)
                }} />
}

type Device = 'desktop' | 'tablet' | 'mobile'

function Project({ id }: { id: string }) {
  const [nonce, bump] = useState(0)
  const refresh = useCallback(() => bump(n => n + 1), [])
  const { value: s } = useLoad(() => api.session(id), [id, nonce])
  const { value: blocks } = useLoad(() => api.transcript(id), [id, nonce])
  const { value: p } = useLoad(() => api.preview(id).catch(() => null), [id, nonce])
  const [text, setText] = useState('')
  const [device, setDevice] = useState<Device>('desktop')
  // the preview can be hidden; the chat is always there
  const [pv, setPv] = useState(() => localStorage.getItem('builder-preview') !== '0')
  const [chatW, setChatW] = useState(() => Number(localStorage.getItem('builder-chatw')) || 400)
  const [path, setPath] = useState('/')
  const [reload, setReload] = useState(0)
  const [hist, setHist] = useState(false)
  const { mine } = useSession()
  const [copied, setCopied] = useState(false)
  const scroller = useRef<HTMLDivElement>(null)
  const wasRunning = useRef(false)
  const done = s?.status === 'terminated' || !!s?.archived_at
  const running = s?.status === 'running'
  useSessionStream(id, refresh, done)

  const togglePreview = () => {
    const next = !pv
    localStorage.setItem('builder-preview', next ? '1' : '0'); setPv(next)
  }
  // dragging the line between the two resizes the chat
  const split = (e: React.PointerEvent) => {
    e.preventDefault()
    const el = e.currentTarget as HTMLElement
    el.setPointerCapture(e.pointerId)
    let w = chatW
    const move = (ev: PointerEvent) => {
      w = Math.round(Math.min(window.innerWidth - 360, Math.max(300, ev.clientX)))
      setChatW(w)
    }
    const up = () => {
      el.releasePointerCapture(e.pointerId)
      el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up)
      localStorage.setItem('builder-chatw', String(w))
    }
    el.addEventListener('pointermove', move); el.addEventListener('pointerup', up)
  }
  // when a turn ends the agent may have restarted the server: reload the frame
  useEffect(() => {
    if (wasRunning.current && !running) setReload(n => n + 1)
    wasRunning.current = !!running
  }, [running])
  // keep the newest message in view
  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight })
  }, [blocks, running])

  if (!s) return <div className="builder" />

  const send = async () => {
    const t = text.trim(); if (!t || running) return
    setText('')
    try { await api.send(id, t); refresh() } catch { setText(t) }
  }
  const base = p?.url ?? null
  const src = base ? base.replace(/\/$/, '') + (path === '/' ? '' : path) : null
  const share = async () => {
    if (!base) return
    await navigator.clipboard?.writeText(base)
    setCopied(true); setTimeout(() => setCopied(false), 2000)
  }
  const dev = (d: Device, label: string, I: () => React.JSX.Element) => (
    <button className={`btn icon${device === d ? ' pressed' : ''}`} title={label} aria-label={label}
            onClick={() => setDevice(d)}><I /></button>
  )

  return (
    <div className={`builder${pv ? '' : ' nopreview'}`}
         style={{ '--chatw': `${chatW}px` } as React.CSSProperties}>
      <header className="btop">
        <div className="tl">
          <a href="/" className="mark" title="Home">P</a>
          <ProjectName id={id} title={s.title || 'Untitled project'} onSaved={refresh} />
          <span className="sp" />
          <button className={`btn icon${pv ? '' : ' pressed'}`} onClick={togglePreview}
                  title={pv ? 'Hide preview' : 'Show preview'}
                  aria-label={pv ? 'Hide preview' : 'Show preview'}><IPanelR /></button>
        </div>
        <div className="tr">
          {pv && <>
          <span className="btn tab"><IEye />Preview</span>
          <span className="sep" />
          {dev('desktop', 'Desktop view', IDesk)}
          {dev('tablet', 'Tablet view', ITablet)}
          {dev('mobile', 'Mobile view', IPhone)}
          <form className="pathbox" onSubmit={e => {
            e.preventDefault()
            const v = new FormData(e.currentTarget).get('path')?.toString().trim() || '/'
            setPath(v.startsWith('/') ? v : '/' + v)
          }}>
            <input name="path" key={path} defaultValue={path} placeholder="Find page or enter path"
                   aria-label="Page path" spellCheck={false} />
          </form>
          <button className="btn icon" title="Refresh" aria-label="Refresh"
                  onClick={() => setReload(n => n + 1)}><IRefresh /></button>
          {src && <a className="btn icon" href={src} target="_blank" rel="noreferrer"
                     title="Open in new tab" aria-label="Open in new tab"><IOut /></a>}
          </>}
          <span className="sp" />
          <button className={`btn${hist ? ' pressed' : ''}`} onClick={() => setHist(h => !h)}
                  title="Versions of this project's files"><IHistory />History</button>
          <a href={`/#/platform/sessions/${id}`} className="btn">View in console</a>
          <button className="btn solid" onClick={share} disabled={!base}
                  title="Copy a link anyone can open to see the app">{copied ? 'Link copied' : 'Share'}</button>
        </div>
      </header>
      {pv && <div className="bsplit" onPointerDown={split} onDoubleClick={() => { setChatW(400); localStorage.setItem('builder-chatw', '400') }}
                          role="separator" aria-orientation="vertical" aria-label="Resize chat"
                          title="Drag to resize, double-click to reset" />}
      <div className="bbody">
        {hist && <History id={id} canEdit={mine(s.owner)} running={!!running}
                          onClose={() => setHist(false)}
                          onRestored={() => { refresh(); setReload(n => n + 1) }} />}
        <div className="bchat">
          <div className="bscroll" ref={scroller}><Chat blocks={blocks ?? []} running={!!running} /></div>
          {done ? <div className="bended">This project's session has ended.</div> : (
            <div className="bcomposer">
              <textarea rows={1} value={text} placeholder={running ? 'Building…' : 'Ask Builder…'}
                        onChange={e => setText(e.target.value)}
                        onKeyDown={e => {
                          if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send() }
                        }} />
              {running
                ? <button className="go" onClick={async () => { await api.interrupt(id); refresh() }}
                          aria-label="Stop" title="Stop"><IStop /></button>
                : <button className="go" disabled={!text.trim()} onClick={send} aria-label="Send"><IUp /></button>}
            </div>
          )}
        </div>
        {pv && <div className="bpreview">
          <div className={`frame ${device}`}>
            {src
              ? <iframe key={`${src}#${reload}`} src={src} title="Preview" />
              : <div className="waiting">{running ? 'Starting live preview…'
                  : p?.reason?.startsWith('the sandbox') ? 'Preview stopped. Send a message and it restarts from your last saved version.'
                  : 'Your app appears here once it is built.'}</div>}
          </div>
        </div>}
      </div>
    </div>
  )
}
