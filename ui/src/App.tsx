import { type ReactElement, useEffect, useState } from 'react'
import { Unauthorized, api } from './api'
import { Session, useSession } from './session'
import { signOut, syncCookie } from './auth'
import { interceptLinks, redirectOldHash, usePath } from './nav'
import { IAgents, IDocs, IMemory, IPanel, IPeople, ISessions, ISignOut } from './icons'
import { Agents } from './screens/Agents'
import { AgentDetail } from './screens/AgentDetail'
import { Builder } from './screens/Builder'
import { Home } from './screens/Home'
import { MemoryStore, MemoryStores } from './screens/Memory'
import { People } from './screens/People'
import { Sessions } from './screens/Sessions'
import { SessionDetail } from './screens/SessionDetail'
import { SignInDialog, SignInPage } from './screens/SignIn'

/** The console's rail: 48px of icons, expandable to labels. Its nav is grouped
 *  under a product heading, and ours has exactly one group to put things in. */
function Rail({ section, admin, authed }: { section: string; admin: boolean; authed: boolean }) {
  const { signIn } = useSession()
  const [open, setOpen] = useState(() => localStorage.getItem('rail') === '1')
  const toggle = () => setOpen(v => { localStorage.setItem('rail', v ? '0' : '1'); return !v })
  const item = (id: string, label: string, Icon: () => ReactElement) => (
    <a href={`/platform/${id}`} className={section === id ? 'on' : ''} title={open ? undefined : label}>
      <Icon /><span>{label}</span>
    </a>
  )
  return (
    <nav className={`rail${open ? ' open' : ''}`}>
      <a href="/" className="mark" title="Home">P</a>
      <div className="group">Managed agents</div>
      {item('agents', 'Agents', IAgents)}
      {item('sessions', 'Sessions', ISessions)}
      {authed && item('memory', 'Memory', IMemory)}
      {admin && item('people', 'People', IPeople)}
      <div className="spacer" />
      {/* a plain link out, not a route: the docs are static pages beside the app */}
      <a href="/docs/" target="_blank" rel="noopener" title={open ? undefined : 'Documentation'}>
        <IDocs /><span>Docs</span>
      </a>
      <button className="railbtn" onClick={authed ? signOut : signIn}
              title={open ? undefined : authed ? 'Sign out' : 'Sign in'}>
        <ISignOut /><span>{authed ? 'Sign out' : 'Sign in'}</span>
      </button>
      <button className="railbtn" onClick={toggle}
              title={open ? 'Collapse sidebar' : 'Expand sidebar'}>
        <IPanel /><span>Collapse</span>
      </button>
    </nav>
  )
}

// before the first render, so the first screen drawn is already the right one
redirectOldHash()

export function App() {
  const path = usePath()
  useEffect(interceptLinks, [])
  // "unknown" until the first call answers, so the gate never flashes in front of
  // a server that wants no token at all
  const [authed, setAuthed] = useState<boolean | null>(null)
  const [admin, setAdmin] = useState(false)
  const [meId, setMeId] = useState<string | null>(null)
  useEffect(() => {
    syncCookie()                   // a cookie can expire while localStorage does not
    api.me().then(() => setAuthed(true))
      .catch(err => setAuthed(!(err instanceof Unauthorized)))
  }, [])
  useEffect(() => {
    if (authed) api.me().then(m => { setAdmin(m.admin); setMeId(m.id) }).catch(() => setAdmin(false))
  }, [authed])
  const [dialog, setDialog] = useState(false)
  if (authed === null) return <div className="shell" />
  // product screens have real paths: /builder, /builder/<project>
  const product = path.match(/^\/builder(?:\/([^/]+))?\/?$/)
  // the console lives under /platform/<section>/<id>
  const [, root, sectionRaw, id] = path.split('/')
  const section = root === 'platform' ? sectionRaw || 'agents' : ''
  // the home screen and the Builder landing page are open to everyone; a project,
  // and the console, are a person's own, so they ask for a sign-in
  const open = product ? !product[1] : !section || section === 'agents' || section === 'sessions'
  if (!authed && !open) return <SignInPage onDone={() => setAuthed(true)} />
  const nav = section === 'agents' ? 'agents' : section === 'people' && admin ? 'people'
    : section === 'memory' ? 'memory' : 'sessions'
  const screen = product ? <Builder key={product[1] ?? ''} sessionId={product[1]} />
    : !section ? <Home />    // a product screen too: no console rail
    : (
    <div className="shell">
      <Rail section={nav} admin={admin} authed={authed} />
      <div className="content">
        {/* the session screen owns the viewport height so only its transcript
            scrolls; every other screen scrolls the page normally */}
        <div className={`wrap${section === 'sessions' && id ? ' tall' : ''}`}>
          {nav === 'people' ? <People />
            : nav === 'memory'
            ? (id ? <MemoryStore key={id} id={id} /> : <MemoryStores />)
            : section === 'agents'
            ? (id ? <AgentDetail key={id} id={id} /> : <Agents />)
            : (id ? <SessionDetail key={id} id={id} /> : <Sessions />)}
        </div>
      </div>
    </div>
  )
  return (
    <Session.Provider value={{ authed, admin, id: meId, signIn: () => setDialog(true) }}>
      {screen}
      {dialog && !authed && (
        <SignInDialog onDone={() => { setDialog(false); setAuthed(true) }}
                      onClose={() => setDialog(false)} />
      )}
    </Session.Provider>
  )
}
