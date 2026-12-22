import { useEffect, useState } from 'react'

/** Real paths for every screen: /, /builder/..., /platform/<section>/<id>. The
 *  server answers each of those with the same page (api/server.py). */
export function usePath() {
  const [path, setPath] = useState(location.pathname)
  useEffect(() => {
    const on = () => setPath(location.pathname)
    addEventListener('popstate', on)
    return () => removeEventListener('popstate', on)
  }, [])
  return path
}

export function navigate(path: string) {
  if (path === location.pathname + location.search) return
  history.pushState(null, '', path)
  dispatchEvent(new PopStateEvent('popstate'))
  scrollTo(0, 0)
}

/** The paths this app draws. Anything else on the host (/docs, /memstore, other
 *  apps) is a real page load, so a link there must not be caught. */
const OURS = /^\/(?:$|platform(?:\/|$)|builder(?:\/|$))/

/** Links to our own screens change the screen without reloading the page. A
 *  modified click, a new tab or a download still does what the browser would. */
export function interceptLinks() {
  const on = (e: MouseEvent) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
    const a = (e.target as Element | null)?.closest?.('a')
    if (!a || a.target === '_blank' || a.hasAttribute('download')) return
    const url = new URL(a.href, location.href)
    if (url.origin !== location.origin || !OURS.test(url.pathname) || url.hash) return
    e.preventDefault()
    navigate(url.pathname + url.search)
  }
  document.addEventListener('click', on)
  return () => document.removeEventListener('click', on)
}

/** The console used to live behind a hash (/#/platform/sessions/<id>). Links like
 *  that are still out there, so they are rewritten to the real path on load. */
export function redirectOldHash() {
  const h = location.hash
  if (!h.startsWith('#/')) return
  const path = h.slice(1).replace(/^\/agents|^\/sessions/, m => '/platform' + m)
  history.replaceState(null, '', path === '/' ? '/' : path)
}
