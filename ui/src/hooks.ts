import { useCallback, useEffect, useRef, useState } from 'react'

/** Hash routing, small enough not to warrant a router. */
export function useHash() {
  const [hash, setHash] = useState(location.hash || '#/sessions')
  useEffect(() => {
    const on = () => setHash(location.hash || '#/sessions')
    addEventListener('hashchange', on)
    if (!location.hash) location.hash = '#/sessions'
    return () => removeEventListener('hashchange', on)
  }, [])
  return hash
}
export const go = (h: string) => { location.hash = h }

/** Load once, and expose a refetch. `deps` re-runs it. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [value, setValue] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const fnRef = useRef(fn); fnRef.current = fn
  const reload = useCallback(() => {
    let live = true
    fnRef.current().then(v => live && setValue(v)).catch(e => live && setError(e.message))
    return () => { live = false }
  }, [])
  useEffect(reload, deps)          // eslint-disable-line react-hooks/exhaustive-deps
  return { value, error, reload }
}

/**
 * Subscribe to a session's event stream and call `onEvent` when anything
 * material happens.
 *
 * The server hangs up once the session settles, and EventSource reconnects a
 * few seconds later -- that is how a session someone else restarts gets picked
 * up. The reconnect is only cheap because the server resumes from
 * `Last-Event-ID`, which the browser sends for us; without it every reconnect
 * replayed the whole log and the screen refetched itself forever.
 *
 * A terminated session is different: nothing more will ever arrive, so we stop
 * reconnecting rather than poll a grave.
 */
export function useSessionStream(id: string, onEvent: () => void, done = false) {
  const cb = useRef(onEvent); cb.current = onEvent
  useEffect(() => {
    if (done) return
    const es = new EventSource(`/v1/sessions/${id}/events/stream`)
    const types = ['session.status_running', 'session.status_idle', 'session.status_terminated',
      'agent.message', 'agent.tool_use', 'agent.tool_result', 'session.error']
    const h = () => cb.current()
    types.forEach(t => es.addEventListener(t, h))
    return () => es.close()
  }, [id, done])
}
