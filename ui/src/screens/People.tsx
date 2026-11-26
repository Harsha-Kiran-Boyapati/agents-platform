import { type Person, ago, api } from '../api'
import { useLoad } from '../hooks'
import { IPlus } from '../icons'
import { Actions, Empty, FormDialog, Pill, Skeleton } from '../ui'

const usd = (cents: number) => `$${(cents / 100).toFixed(2)}`

/** Dollars typed by a person, cents sent to the server. Whole cents only: a cap is
 *  money, and "1.005" is a typo, not a request for half a cent. */
function cents(text: string | undefined, fallback?: number): number | undefined {
  const t = (text ?? '').trim()
  if (!t) return fallback
  if (!/^\d+(\.\d{1,2})?$/.test(t)) throw new Error('cap is dollars, such as 2 or 2.50')
  return Math.round(parseFloat(t) * 100)
}

function Invite({ onDone }: { onDone: () => void }) {
  return (
    <FormDialog
      trigger={<button className="primary"><IPlus />Invite someone</button>}
      title="Invite someone" cta="Invite"
      fields={[
        { key: 'email', label: 'Google account email', ph: 'alice@gmail.com' },
        { key: 'cap', label: 'Spending cap, in dollars (optional)', ph: 'default' },
      ]}
      submit={async v => {
        const email = (v.email ?? '').trim()
        if (!email.includes('@')) throw new Error('enter the Google account email to invite')
        await api.invite({ email, spend_cap_cents: cents(v.cap) })
      }}
      onDone={onDone} />
  )
}

function SetCap({ p, onDone }: { p: Person; onDone: () => void }) {
  return (
    <FormDialog
      trigger={<button className="ghost">Set cap</button>}
      title={`Spending cap for ${p.email ?? p.label}`} cta="Save"
      fields={[{ key: 'cap', label: `Dollars (now ${usd(p.spend_cap_cents)}, spent ${usd(p.spent_cents)})`,
                 ph: (p.spend_cap_cents / 100).toFixed(2) }]}
      submit={async v => {
        const c = cents(v.cap)
        if (c === undefined) throw new Error('enter a dollar amount')
        await api.setCap(p.id, c)
      }}
      onDone={onDone} />
  )
}

/** Admin only -- the server answers 404 to anyone else, so this screen is only ever
 *  reached by someone it works for. Who may use the platform is decided here, not in
 *  Google: an address that is not on this list is turned away at sign-in. */
export function People() {
  const { value: people, reload } = useLoad(() => api.people(), [])
  return (
    <>
      <div className="page">
        <div><h1>People</h1>
          <p className="sub">Who may sign in with Google, and how much each may spend.</p></div>
        <Invite onDone={reload} />
      </div>
      <table className="tbl">
        <thead><tr>
          <th>Person</th><th>Cap</th><th>Spent</th><th>Status</th><th>Invited</th>
          <th className="acts" />
        </tr></thead>
        <tbody>
          {!people
            ? <Skeleton cols={[200, 60, 60, 60, 80, 14]} />
            : people.map(p => (
              <tr key={p.id}>
                <td className="name">{p.email ?? p.label}
                  {p.email && p.label !== p.email && <span className="dim"> · {p.label}</span>}</td>
                <td>{usd(p.spend_cap_cents)}</td>
                <td className={p.spent_cents >= p.spend_cap_cents ? 'err' : ''}>{usd(p.spent_cents)}</td>
                <td><Pill status={p.revoked_at ? 'archived' : 'active'}>
                  {p.revoked_at ? 'Revoked' : 'Active'}</Pill></td>
                <td className="dim">{ago(p.created_at)}</td>
                <td className="acts">
                  {!p.revoked_at && <>
                    <SetCap p={p} onDone={reload} />
                    <Actions label={`More actions for ${p.email ?? p.label}`} items={[
                      { label: 'Revoke access', danger: true, run: async () => {
                          if (!confirm(`Revoke ${p.email ?? p.label}? They are signed out everywhere at once.`)) return
                          await api.revokePerson(p.id); reload() } },
                    ]} /></>}
                </td>
              </tr>
            ))}
        </tbody>
      </table>
      {people && !people.length &&
        <Empty action={<Invite onDone={reload} />}>
          Nobody is invited yet. Invite a Google account and they can sign in.</Empty>}
    </>
  )
}
