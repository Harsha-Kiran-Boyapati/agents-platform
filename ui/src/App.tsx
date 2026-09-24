import { type ReactElement, useState } from 'react'
import { useHash } from './hooks'
import { IAgents, IPanel, ISessions } from './icons'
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
      <button className="railbtn" onClick={toggle}
              title={open ? 'Collapse sidebar' : 'Expand sidebar'}>
        <IPanel /><span>Collapse</span>
      </button>
    </nav>
  )
}

export function App() {
  const hash = useHash()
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
