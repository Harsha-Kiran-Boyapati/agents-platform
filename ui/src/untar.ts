/** Read a .tar.gz in the browser: gunzip with the built-in stream, then walk the tar
 *  headers. Text files only come back as text; anything else is marked binary. Handles
 *  the long-name extensions GNU and POSIX tar use (`L` and pax `x`). */
export type TarFile = { path: string; size: number; text: string | null }

const dec = new TextDecoder()
const field = (b: Uint8Array, at: number, n: number) => {
  const s = b.subarray(at, at + n)
  const end = s.indexOf(0)
  return dec.decode(end < 0 ? s : s.subarray(0, end))
}

export async function untar(gz: ArrayBuffer): Promise<TarFile[]> {
  const stream = new Blob([gz]).stream().pipeThrough(new DecompressionStream('gzip'))
  const b = new Uint8Array(await new Response(stream).arrayBuffer())
  const out: TarFile[] = []
  let longName: string | null = null
  for (let i = 0; i + 512 <= b.length;) {
    if (b[i] === 0) break                                   // end-of-archive blocks
    let name = field(b, i, 100)
    const size = parseInt(field(b, i + 124, 12).trim() || '0', 8)
    const type = String.fromCharCode(b[i + 156] || 48)
    const prefix = field(b, i + 345, 155)
    if (prefix) name = `${prefix}/${name}`
    const body = b.subarray(i + 512, i + 512 + size)
    i += 512 + Math.ceil(size / 512) * 512
    if (type === 'L') { longName = dec.decode(body).replace(/\0+$/, ''); continue }
    if (type === 'x') {
      const m = dec.decode(body).match(/\d+ path=([^\n]+)\n/)
      if (m) longName = m[1]
      continue
    }
    if (type !== '0' && type !== '\0') { longName = null; continue }   // directories, links
    const path = (longName ?? name).replace(/^\.\//, '')
    longName = null
    const binary = body.subarray(0, 4096).includes(0)
    out.push({ path, size, text: binary ? null : dec.decode(body) })
  }
  return out.sort((a, c) => a.path.localeCompare(c.path))
}
