import { type ReactElement, useEffect, useState } from 'react'
import { Unauthorized, api } from './api'
import { setToken, syncCookie } from './auth'
import { useHash } from './hooks'
import { IAgents, IDocs, IPanel, ISessions } from './icons'
import { Agents } from './screens/Agents'
import { AgentDetail } from './screens/AgentDetail'
import { Sessions } from './screens/Sessions'
import { SessionDetail } from './screens/SessionDetail'

/** The console's rail: 48px of icons, expandable to labels. Its nav is grouped
 *  under a product heading, and ours has exactly one group to put things in. */
function Rail({ section }: { section: string }) {
  const [open, setOpen] = useState(() => localStorage.getItem('rail') === '1')
  const toggle = () => setOpen(v => { localStorage.setItem('rail', v ? '0' : '1'); return !v })
  const item = (id: string, label: string, Icon: () => ReactElement) => (
    <a href={`#/${id}`} className={section === id ? 'on' : ''} title={open ? undefined : label}>
      <Icon /><span>{label}</span>
    </a>
  )
  return (
    <nav className={`rail${open ? ' open' : ''}`}>
      <div className="mark">P</div>
      <div className="group">Managed agents</div>
      {item('agents', 'Agents', IAgents)}
      {item('sessions', 'Sessions', ISessions)}
      <div className="spacer" />
      {/* a plain link out, not a route: the docs are static pages beside the app */}
      <a href="/docs/" target="_blank" rel="noopener" title={open ? undefined : 'Documentation'}>
        <IDocs /><span>Docs</span>
      </a>
      <button className="railbtn" onClick={toggle}
              title={open ? 'Collapse sidebar' : 'Expand sidebar'}>
        <IPanel /><span>Collapse</span>
      </button>
    </nav>
  )
}

/** The token gate.
 *
 *  Shown when `/v1` answers 401, not when a token is merely absent: the server
 *  may have no token configured, which is the normal local case, and asking for
 *  one there would be a wall in front of nothing.
 */
function Gate({ onDone }: { onDone: () => void }) {
  const [value, setValue] = useState('')
  const [error, setError] = useState<string | null>(null)
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setToken(value)
    try {
      await api.agents()           // prove it before dismissing the gate
      onDone()
    } catch (err) {
      setToken('')                 // do not leave a bad token behind
      setError(err instanceof Unauthorized ? 'That token was rejected.'
                                           : String(err).slice(0, 140))
    }
  }
  return (
    <div className="gate">
      <form onSubmit={submit}>
        <h1>This platform needs a token</h1>
        <p>The value of <code>PLATFORM_API_TOKEN</code> on the server.</p>
        <input autoFocus type="password" value={value} placeholder="token"
               onChange={e => { setValue(e.target.value); setError(null) }} />
        <button type="submit" disabled={!value.trim()}>Continue</button>
        {error && <p className="err">{error}</p>}
        {/* before a token exists, this is the only way to learn what the thing is */}
        <p><a href="/docs/">What is this? Read the documentation &rarr;</a></p>
      </form>
    </div>
  )
}

export function App() {
  const hash = useHash()
  // "unknown" until the first call answers, so the gate never flashes in front of
  // a server that wants no token at all
  const [authed, setAuthed] = useState<boolean | null>(null)
  useEffect(() => {
    syncCookie()                   // a cookie can expire while localStorage does not
    api.agents().then(() => setAuthed(true))
      .catch(err => setAuthed(!(err instanceof Unauthorized)))
  }, [])
  if (authed === null) return <div className="shell" />
  if (!authed) return <Gate onDone={() => setAuthed(true)} />
  const [, section, id] = hash.split('/')
  const nav = section === 'agents' ? 'agents' : 'sessions'
  return (
    <div className="shell">
      <Rail section={nav} />
      <div className="content">
        {/* the session screen owns the viewport height so only its transcript
            scrolls; every other screen scrolls the page normally */}
        <div className={`wrap${section === 'sessions' && id ? ' tall' : ''}`}>
          {section === 'agents'
            ? (id ? <AgentDetail key={id} id={id} /> : <Agents />)
            : (id ? <SessionDetail key={id} id={id} /> : <Sessions />)}
        </div>
      </div>
    </div>
  )
}
