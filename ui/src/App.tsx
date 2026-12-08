import { type ReactElement, useEffect, useRef, useState } from 'react'
import { Unauthorized, api } from './api'
import { exchangeGoogleCredential, googleClientId, setToken, signOut, syncCookie } from './auth'
import { useHash } from './hooks'
import { usePath } from './nav'
import { IAgents, IDocs, IPanel, IPeople, ISessions, ISignOut } from './icons'
import { Agents } from './screens/Agents'
import { AgentDetail } from './screens/AgentDetail'
import { Builder } from './screens/Builder'
import { Home } from './screens/Home'
import { People } from './screens/People'
import { Sessions } from './screens/Sessions'
import { SessionDetail } from './screens/SessionDetail'

/** The console's rail: 48px of icons, expandable to labels. Its nav is grouped
 *  under a product heading, and ours has exactly one group to put things in. */
function Rail({ section, admin }: { section: string; admin: boolean }) {
  const [open, setOpen] = useState(() => localStorage.getItem('rail') === '1')
  const toggle = () => setOpen(v => { localStorage.setItem('rail', v ? '0' : '1'); return !v })
  const item = (id: string, label: string, Icon: () => ReactElement) => (
    <a href={`#/${id}`} className={section === id ? 'on' : ''} title={open ? undefined : label}>
      <Icon /><span>{label}</span>
    </a>
  )
  return (
    <nav className={`rail${open ? ' open' : ''}`}>
      <a href="#/" className="mark" title="Home">P</a>
      <div className="group">Managed agents</div>
      {item('agents', 'Agents', IAgents)}
      {item('sessions', 'Sessions', ISessions)}
      {admin && item('people', 'People', IPeople)}
      <div className="spacer" />
      {/* a plain link out, not a route: the docs are static pages beside the app */}
      <a href="/docs/" target="_blank" rel="noopener" title={open ? undefined : 'Documentation'}>
        <IDocs /><span>Docs</span>
      </a>
      <button className="railbtn" onClick={signOut}
              title={open ? undefined : 'Sign out'}>
        <ISignOut /><span>Sign out</span>
      </button>
      <button className="railbtn" onClick={toggle}
              title={open ? 'Collapse sidebar' : 'Expand sidebar'}>
        <IPanel /><span>Collapse</span>
      </button>
    </nav>
  )
}

/** Google's own button, rendered by their script. We never see a password: what comes
 *  back is a signed one-time proof, which the server checks and exchanges for a
 *  login of its own. Whether that person may come in is the server's decision. */
function GoogleSignIn({ clientId, onDone }: { clientId: string; onDone: () => void }) {
  const box = useRef<HTMLDivElement>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    const script = document.createElement('script')
    script.src = 'https://accounts.google.com/gsi/client'
    script.async = true
    script.onload = () => {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const g = (window as any).google?.accounts?.id
      if (!g || !box.current) return
      g.initialize({
        client_id: clientId,
        callback: async (resp: { credential: string }) => {
          const r = await exchangeGoogleCredential(resp.credential)
          if (r.ok) onDone()
          else setError(r.invited
            ? 'Google did not accept that sign-in. Try again.'
            : `${r.email} is not on the access list yet. Ask the owner to invite that address.`)
        },
      })
      g.renderButton(box.current, { theme: 'outline', size: 'large', text: 'signin_with' })
    }
    document.head.appendChild(script)
    return () => { script.remove() }
  }, [clientId, onDone])
  return (<>
    <div ref={box} />
    {error && <p className="err">{error}</p>}
  </>)
}

/** The gate.
 *
 *  Shown when `/v1` answers 401, not when a credential is merely absent: the server
 *  may want none, which is the normal local case, and asking there would be a wall in
 *  front of nothing. Google sign-in appears only if the server has it configured.
 */
function Gate({ onDone }: { onDone: () => void }) {
  const [value, setValue] = useState('')
  const [error, setError] = useState<string | null>(null)
  // undefined until the server has said, so the token box never flashes in front of Google
  const [clientId, setClientId] = useState<string | null | undefined>(undefined)
  useEffect(() => { googleClientId().then(setClientId) }, [])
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
        {clientId === undefined ? null : clientId ? <>
          <h1>Sign in</h1>
          <p>Access is by invitation. Sign in with the Google account that was invited.</p>
          <GoogleSignIn clientId={clientId} onDone={onDone} />
          <p className="or">No button? An ad or tracker blocker may be hiding Google&rsquo;s sign-in.</p>
        </> : <>
          {/* no Google on this server (local development): the token is the way in */}
          <h1>This platform needs a token</h1>
          <p>The value of <code>PLATFORM_API_TOKEN</code> on the server.</p>
          <input autoFocus type="password" value={value} placeholder="token"
                 onChange={e => { setValue(e.target.value); setError(null) }} />
          <button type="submit" disabled={!value.trim()}>Continue</button>
        </>}
        {error && <p className="err">{error}</p>}
        {/* before signing in, this is the only way to learn what the thing is */}
        <p><a href="/docs/">What is this? Read the documentation &rarr;</a></p>
      </form>
    </div>
  )
}

export function App() {
  const hash = useHash()
  const path = usePath()
  // "unknown" until the first call answers, so the gate never flashes in front of
  // a server that wants no token at all
  const [authed, setAuthed] = useState<boolean | null>(null)
  const [admin, setAdmin] = useState(false)
  useEffect(() => {
    syncCookie()                   // a cookie can expire while localStorage does not
    api.agents().then(() => setAuthed(true))
      .catch(err => setAuthed(!(err instanceof Unauthorized)))
  }, [])
  useEffect(() => {
    if (authed) api.me().then(m => setAdmin(m.admin)).catch(() => setAdmin(false))
  }, [authed])
  if (authed === null) return <div className="shell" />
  if (!authed) return <Gate onDone={() => setAuthed(true)} />
  // product screens have real paths: /builder, /builder/<project>
  const product = path.match(/^\/builder(?:\/([^/]+))?\/?$/)
  if (product) return <Builder key={product[1] ?? ''} sessionId={product[1]} />
  const [, section, id] = hash.split('/')
  // the home screen is a product screen too: no console rail
  if (!section) return <Home />
  const nav = section === 'agents' ? 'agents' : section === 'people' && admin ? 'people' : 'sessions'
  return (
    <div className="shell">
      <Rail section={nav} admin={admin} />
      <div className="content">
        {/* the session screen owns the viewport height so only its transcript
            scrolls; every other screen scrolls the page normally */}
        <div className={`wrap${section === 'sessions' && id ? ' tall' : ''}`}>
          {nav === 'people' ? <People />
            : section === 'agents'
            ? (id ? <AgentDetail key={id} id={id} /> : <Agents />)
            : (id ? <SessionDetail key={id} id={id} /> : <Sessions />)}
        </div>
      </div>
    </div>
  )
}
