/** Syntax colouring for the Code tab, kept tiny on purpose: one regex per language,
 *  tried left to right, each match wrapped in a `t-<kind>` span. Not a parser: it
 *  only has to make a small app's files easy to read. Unknown languages stay plain.
 *  Rules use non-capturing groups only; the outer group index says which rule hit. */
import type { ReactNode } from 'react'

type Rule = [kind: string, re: string]

const STR = String.raw`'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"`
const NUM = String.raw`\b(?:0x[\da-fA-F]+|\d[\d_]*(?:\.\d+)?(?:e[+-]?\d+)?)\b`

const JS: Rule[] = [
  ['com', String.raw`\/\/[^\n]*|\/\*[\s\S]*?\*\/`],
  ['str', STR + '|`(?:\\\\.|[^`\\\\])*`'],
  ['tag', String.raw`<\/?[A-Za-z][\w.-]*|(?<!=)\/?>`],
  // JSX text right after a tag on the same line stays plain ("stored in SQLite")
  ['txt', String.raw`(?<=<\/?[A-Za-z][\w.-]*(?:\s[^<>]*)?>)[^<>{}\n]+`],
  ['kw', String.raw`\b(?:import|from|export|default|const|let|var|function|return|if|else|for|while|do|switch|case|break|continue|new|async|await|try|catch|finally|throw|class|extends|type|interface|as|of|in|typeof|instanceof|void|yield|delete|enum|implements|readonly|static|satisfies)\b`],
  ['lit', String.raw`\b(?:true|false|null|undefined|this)\b`],
  ['num', NUM],
  ['fn', String.raw`\b[A-Za-z_$][\w$]*(?=\s*\()`],
  ['typ', String.raw`\b[A-Z][\w$]*\b`],
]
const JSON_: Rule[] = [
  ['prop', String.raw`"(?:\\.|[^"\\\n])*"(?=\s*:)`],
  ['str', STR],
  ['lit', String.raw`\b(?:true|false|null)\b`],
  ['num', String.raw`-?` + NUM],
]
const CSS: Rule[] = [
  ['com', String.raw`\/\*[\s\S]*?\*\/`],
  ['str', STR],
  ['kw', String.raw`@[\w-]+`],
  ['prop', String.raw`--[\w-]+|\b[a-z-]+(?=\s*:[^:{]*[;}\n])`],
  ['num', String.raw`#[\da-fA-F]{3,8}\b|-?\b\d*\.?\d+(?:px|r?em|%|vh|vw|s|ms|deg|fr)?\b`],
  ['fn', String.raw`\b[\w-]+(?=\()`],
  ['tag', String.raw`[.#][A-Za-z_][\w-]*|\b[a-z][\w-]*(?=[^{};]*\{)`],
]
const HTML: Rule[] = [
  ['com', String.raw`<!--[\s\S]*?-->`],
  ['tag', String.raw`<\/?[A-Za-z][\w-]*|\/?>`],
  ['prop', String.raw`\b[\w-]+(?==)`],
  ['str', STR],
]

const BY_EXT: Record<string, Rule[]> = {
  js: JS, jsx: JS, ts: JS, tsx: JS, mjs: JS, cjs: JS,
  json: JSON_, css: CSS, html: HTML, svg: HTML,
}
const compiled = new Map<Rule[], RegExp>()

export function highlight(text: string, path: string): ReactNode {
  const rules = BY_EXT[path.split('.').pop()?.toLowerCase() ?? '']
  if (!rules || text.length > 150_000) return text
  let re = compiled.get(rules)
  if (!re) compiled.set(rules, re = new RegExp(rules.map(r => `(${r[1]})`).join('|'), 'g'))
  re.lastIndex = 0
  const out: ReactNode[] = []
  let last = 0
  for (let m: RegExpExecArray | null; (m = re.exec(text));) {
    if (!m[0]) { re.lastIndex++; continue }
    if (m.index > last) out.push(text.slice(last, m.index))
    const g = m.findIndex((v, i) => i > 0 && v !== undefined)
    out.push(<span key={m.index} className={`t-${rules[g - 1][0]}`}>{m[0]}</span>)
    last = re.lastIndex
  }
  out.push(text.slice(last))
  return out
}
