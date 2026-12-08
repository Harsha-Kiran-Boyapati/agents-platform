import { type Agent, api } from '../api'
import { useLoad } from '../hooks'

/** The home screen: what this is, and a card per product built on it.
 *
 *  Products are agents whose `metadata.product` is set, so registering a new
 *  one (an SRE agent, equity research) adds its card without touching this
 *  file. Several versions or copies of one product collapse to its newest. */
export function Home() {
  const { value: agents } = useLoad(() => api.agents(), [])
  const products = new Map<string, Agent>()
  for (const a of agents ?? []) {
    const p = a.metadata?.product
    if (!p || a.archived_at) continue
    const seen = products.get(p)
    if (!seen || a.updated_at > seen.updated_at) products.set(p, a)
  }
  const serves = (a: Agent) => a.sandbox?.lifecycle === 'session' && !!a.sandbox?.port

  return (
    <div className="home">
      <header>
        <div className="mark">P</div>
        <span className="sp" />
        <a href="#/sessions">Console</a>
        <a href="/docs/" target="_blank" rel="noopener">Docs</a>
      </header>
      <h1>Agents platform</h1>
      <p className="lede">
        One control plane for agents: durable turns on Temporal, an append-only event log,
        sandboxes that live for a turn or for a session, and evals. The products below run on it.
      </p>
      <div className="cards">
        {[...products.values()].map(a => (
          <a key={a.id} className="product"
             href={serves(a) ? `#/build/${a.id}` : `#/agents/${a.id}`}>
            <b>{a.metadata!.product}</b>
            <span>{a.metadata!.blurb || a.description}</span>
            <em>{serves(a) ? 'Open' : 'View agent'} &rarr;</em>
          </a>
        ))}
        <a className="product quiet" href="#/sessions">
          <b>Console</b>
          <span>Every agent, session, event and cent, as the platform sees them.</span>
          <em>Open &rarr;</em>
        </a>
      </div>
    </div>
  )
}
