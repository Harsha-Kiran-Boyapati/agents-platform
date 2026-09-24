import * as Dialog from '@radix-ui/react-dialog'
import * as Menu from '@radix-ui/react-dropdown-menu'
import { type ReactNode, useState } from 'react'
import { IBox, ICheck, IChevron, ICopy, IDots, ISearch } from './icons'

/** Status as a pill, the way the console shows it -- a dot could not carry the
 *  word, and the word is what you scan a table for. */
export const Pill = ({ status, children }: { status?: string; children?: ReactNode }) => (
  <span className={`pill ${status ?? ''}`}>
    {status === 'running' && <span className="spin" />}
    {children ?? (status ? status[0].toUpperCase() + status.slice(1) : null)}
  </span>
)

export const Chip = ({ children, onClick, title }: {
  children: ReactNode; onClick?: () => void; title?: string
}) => (
  <span className="chip" onClick={onClick} title={title}
        style={onClick ? { cursor: 'pointer' } : undefined}><IBox />{children}</span>
)

/** The id stays whole in the DOM -- CSS clips it. So find-in-page and copy
 *  both still see the real value, which `short()` had destroyed. */
export function CopyId({ id, className = '' }: { id: string; className?: string }) {
  const [done, setDone] = useState(false)
  return (
    <span className={`idcell ${className}`}>
      <span className="mono" title={id}>{id}</span>
      <button className={`copy${done ? ' done' : ''}`} title={`Copy ${id}`}
              onClick={e => {
                e.stopPropagation()
                navigator.clipboard?.writeText(id)
                setDone(true); setTimeout(() => setDone(false), 1200)
              }}>{done ? <ICheck /> : <ICopy />}</button>
    </span>
  )
}

export const Tag = ({ children, kind = '' }: { children: ReactNode; kind?: string }) =>
  <span className={`pill ${kind}`}>{children}</span>

export function Empty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return <div className="empty"><p>{children}</p>{action}</div>
}

export const Crumbs = ({ trail }: { trail: [string, string | null][] }) => (
  <div className="crumbs">
    {trail.map(([label, href], i) => (
      <span key={i} className={href ? '' : 'mono'}>
        {i > 0 && <span className="sep">/&nbsp;</span>}
        {href ? <a href={href}>{label}</a> : label}
      </span>
    ))}
  </div>
)

export const Tile = ({ v, k, title }: { v: ReactNode; k: string; title?: string }) => (
  <div className="tile" title={title}><div className="v">{v}</div><div className="k">{k}</div></div>
)

/** The console's header stat: an icon and a value on the title line, with the
 *  explanation in the tooltip rather than a label underneath. */
export const Stat = ({ icon, v, title }: { icon: ReactNode; v: ReactNode; title?: string }) => (
  <span className="stat" title={title}>{icon}{v}</span>
)

export const Search = ({ value, onChange, placeholder }: {
  value: string; onChange: (v: string) => void; placeholder: string
}) => (
  <div className="search">
    <ISearch />
    <input value={value} placeholder={placeholder} onChange={e => onChange(e.target.value)} />
  </div>
)

export function Filter({ label, value, onChange, options }: {
  label: string; value: string; onChange: (v: string) => void; options: [string, string][]
}) {
  return (
    <label className="filter">
      <span className="k">{label}</span>
      <select value={value} onChange={e => onChange(e.target.value)}>
        {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
      <IChevron />
    </label>
  )
}

/** Rows shaped like the real ones, so the table does not jump when they land. */
export const Skeleton = ({ cols, rows = 5 }: { cols: number[]; rows?: number }) => (
  <>{Array.from({ length: rows }, (_, r) => (
    <tr key={r}>{cols.map((w, c) =>
      <td key={c}><div className="sk" style={{ width: w }} /></td>)}</tr>
  ))}</>
)

type Field = { key: string; label: string; ph?: string; long?: boolean
               options?: [string, string][] }

/** Radix dialog: focus trap, escape, and restore-focus are its job, not ours. */
export function FormDialog({ trigger, title, fields, submit, onDone, cta = 'Create' }: {
  trigger: ReactNode; title: string; fields: Field[]; cta?: string
  submit: (v: Record<string, string>) => Promise<void>; onDone?: () => void
}) {
  const [open, setOpen] = useState(false)
  const [vals, setVals] = useState<Record<string, string>>({})
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const set = (k: string, v: string) => setVals(s => ({ ...s, [k]: v }))
  const init = () => setVals(Object.fromEntries(
    fields.map(f => [f.key, f.options ? f.options[0]?.[0] ?? '' : ''])))

  return (
    <Dialog.Root open={open} onOpenChange={(o) => { setOpen(o); setErr(null); if (o) init() }}>
      <Dialog.Trigger asChild>{trigger}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="scrim" />
        <Dialog.Content className="modal" style={{ position: 'fixed', top: '50%', left: '50%',
          transform: 'translate(-50%,-50%)' }}>
          <Dialog.Title asChild><h2>{title}</h2></Dialog.Title>
          {fields.map(f => (
            <div className="field" key={f.key}>
              <label htmlFor={f.key}>{f.label}</label>
              {f.options
                ? <select id={f.key} value={vals[f.key] ?? ''}
                    onChange={e => set(f.key, e.target.value)}>
                    {f.options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>
                : f.long
                  ? <textarea id={f.key} placeholder={f.ph} value={vals[f.key] ?? ''}
                      onChange={e => set(f.key, e.target.value)} />
                  : <input id={f.key} placeholder={f.ph} value={vals[f.key] ?? ''}
                      onChange={e => set(f.key, e.target.value)} />}
            </div>
          ))}
          {err && <div className="errbox"><b>Could not save</b>{err}</div>}
          <div className="row" style={{ justifyContent: 'flex-end', marginTop: 14 }}>
            <Dialog.Close asChild><button>Cancel</button></Dialog.Close>
            <button className="primary" disabled={busy} onClick={async () => {
              setBusy(true); setErr(null)
              try { await submit(vals); setOpen(false); onDone?.() }
              catch (e) { setErr((e as Error).message) }
              finally { setBusy(false) }
            }}>{busy ? 'Working…' : cta}</button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}


/** The console puts a "⋯" on every row and on the detail header. Radix owns the
 *  keyboard model; we only supply the items. */
export type Action = { label: string; run: () => void | Promise<void>
                       danger?: boolean; disabled?: boolean }

export function Actions({ items, trigger, label = 'More actions' }: {
  items: Action[]; trigger?: ReactNode; label?: string
}) {
  const shown = items.filter(i => !i.disabled)
  if (!shown.length) return null
  return (
    <Menu.Root>
      <Menu.Trigger asChild onClick={e => e.stopPropagation()}>
        {trigger ?? <button className="ghost icon" aria-label={label}><IDots /></button>}
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content className="menu" align="end" sideOffset={4}
                      onClick={e => e.stopPropagation()}>
          {shown.map(i => (
            <Menu.Item key={i.label} className={`mi${i.danger ? ' danger' : ''}`}
                       onSelect={() => { void i.run() }}>{i.label}</Menu.Item>
          ))}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  )
}

/** Client-side, because the API returns the whole list. When it learns to
 *  paginate this becomes the same control over a cursor. */
export function Pager({ page, pages, onPage, total, shown }: {
  page: number; pages: number; onPage: (p: number) => void; total: number; shown: number
}) {
  if (total === 0) return null
  return (
    <div className="pager">
      <span className="count">{shown} of {total}</span>
      <button className="ghost icon" disabled={page === 0} aria-label="Previous page"
              onClick={() => onPage(page - 1)}>‹</button>
      <button className="ghost icon" disabled={page >= pages - 1} aria-label="Next page"
              onClick={() => onPage(page + 1)}>›</button>
    </div>
  )
}

/** A checkbox that selects nothing actionable is worse than no checkbox, so the
 *  bar appears with the selection and carries the bulk verbs. */
export function BulkBar({ n, onClear, items }: {
  n: number; onClear: () => void; items: Action[]
}) {
  if (!n) return null
  return (
    <div className="bulk">
      <span>{n} selected</span>
      <div className="spacer" />
      {items.map(i => (
        <button key={i.label} className={i.danger ? 'danger' : 'ghost'}
                disabled={i.disabled} onClick={() => { void i.run() }}>{i.label}</button>
      ))}
      <button className="ghost" onClick={onClear}>Clear</button>
    </div>
  )
}
