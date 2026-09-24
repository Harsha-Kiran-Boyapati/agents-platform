import { type ReactNode } from 'react'

/**
 * The little of Markdown that models actually emit: bold, italic, inline code,
 * fenced blocks, bullets and numbered lists.
 *
 * Hand-rolled rather than pulled from npm, for one reason: everything here
 * returns React elements. No `dangerouslySetInnerHTML`, so agent output -- which
 * is model-generated text we do not control -- can never become markup. A
 * markdown library would need a sanitiser bolted on to make the same promise.
 *
 * Anything it does not understand falls through as plain text, which is the
 * right failure: unrendered syntax is legible, mangled output is not.
 */

const INLINE = /(\*\*[^*]+\*\*|`[^`\n]+`|\*[^*\n]+\*|_[^_\n]+_)/g

function inline(s: string, key: string): ReactNode[] {
  return s.split(INLINE).filter(Boolean).map((p, i) => {
    const k = `${key}-${i}`
    if (p.startsWith('**') && p.endsWith('**') && p.length > 4)
      return <strong key={k}>{p.slice(2, -2)}</strong>
    if (p.startsWith('`') && p.endsWith('`') && p.length > 2)
      return <code key={k}>{p.slice(1, -1)}</code>
    if (p.length > 2 && ((p.startsWith('*') && p.endsWith('*'))
                      || (p.startsWith('_') && p.endsWith('_'))))
      return <em key={k}>{p.slice(1, -1)}</em>
    return <span key={k}>{p}</span>
  })
}

export function Prose({ text }: { text: string }) {
  const out: ReactNode[] = []
  const lines = text.split('\n')
  let list: ReactNode[] = []
  let fence: string[] | null = null

  const closeList = () => {
    if (!list.length) return
    out.push(<ul key={`u${out.length}`}>{list}</ul>)
    list = []
  }

  // a plain loop, not forEach: TypeScript cannot follow `fence` being
  // reassigned inside a callback and narrows it to `never` afterwards
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]

    if (line.trimStart().startsWith('```')) {
      if (fence !== null) { out.push(<pre key={`f${i}`}>{fence.join('\n')}</pre>); fence = null }
      else { closeList(); fence = [] }
      continue
    }
    if (fence !== null) { fence.push(line); continue }

    const bullet = line.match(/^\s*(?:[-*•]|\d+\.)\s+(.*)$/)
    if (bullet) { list.push(<li key={`l${i}`}>{inline(bullet[1], `l${i}`)}</li>); continue }

    closeList()
    if (!line.trim()) { out.push(<div className="mdgap" key={`g${i}`} />); continue }
    out.push(<p key={`p${i}`}>{inline(line, `p${i}`)}</p>)
  }

  closeList()
  // an unterminated fence still renders -- a truncated stream is common
  if (fence !== null) out.push(<pre key="f-last">{(fence as string[]).join('\n')}</pre>)
  return <div className="md">{out}</div>
}
