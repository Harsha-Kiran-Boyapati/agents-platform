import { api } from '../api'
import { useLoad } from '../hooks'
import { useSession } from '../session'
import { SignInButton } from './SignInButton'

/** The home screen: what this is, and a card per product built on it. Open to
 *  everyone: sign-in is the button at the top right, not a wall.
 *
 *  Products are agents whose `metadata.product` is set, so registering a new
 *  one (an SRE agent, equity research) adds its card without touching this
 *  file. The server collapses copies of one product to its newest. */
export function Home() {
  const { value: products } = useLoad(() => api.products(), [])
  const { authed } = useSession()
  // signed out, the platform opens on its public screen: the agents
  const platform = authed ? '#/platform/sessions' : '#/platform/agents'

  return (
    <div className="home">
      <header>
        <div className="mark">P</div>
        <span className="sp" />
        <a href={platform}>Platform</a>
        <a href="/docs/" target="_blank" rel="noopener">Docs</a>
        <SignInButton className="homebtn" />
      </header>
      <h1>Agents platform</h1>
      <p className="lede">
        One control plane for agents: durable turns on Temporal, an append-only event log,
        sandboxes that live for a turn or for a session, and evals. The products below run on it.
      </p>
      <div className="cards">
        {(products ?? []).map(p => (
          <a key={p.id} className="product" href={p.path || '#/platform/agents'}>
            <b>{p.product}</b>
            <span>{p.blurb}</span>
            <em>Open &rarr;</em>
          </a>
        ))}
        {/* always shown; signed out, it asks for a sign-in first */}
        <a className="product quiet" href={platform}>
          <b>Platform</b>
          <span>The control plane itself: every agent, session, event and cent, as the platform sees them.
            {!authed && ' Browse the agents now; sign in for sessions.'}</span>
          <em>Open &rarr;</em>
        </a>
      </div>
    </div>
  )
}
