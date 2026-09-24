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


/**
 * A draggable column width, persisted.
 *
 * Pointer capture rather than window listeners: the drag keeps receiving moves
 * even when the cursor outruns the 6px handle, which it always does.
 */
export function useResizable(key: string, initial: number, min: number, max: number,
                             keepForRest = 420) {
  const [w, setW] = useState(() => {
    try { return Number(localStorage.getItem(key)) || initial } catch { return initial }
  })
  // a width stored on a wider window must not strand the transcript on a
  // narrower one, so it is re-clamped against the viewport on mount and resize
  useEffect(() => {
    const fit = () => setW(cur => Math.max(min,
      Math.min(cur, Math.max(min, window.innerWidth - keepForRest - 120))))
    fit()
    addEventListener('resize', fit)
    return () => removeEventListener('resize', fit)
  }, [min, keepForRest])
  const [dragging, setDragging] = useState(false)
  const onPointerDown = useCallback((e: React.PointerEvent) => {
    e.preventDefault()
    const el = e.currentTarget as HTMLElement
    el.setPointerCapture(e.pointerId)
    const startX = e.clientX, startW = w
    setDragging(true)
    // the panel may not grow so far that the transcript has nowhere to live:
    // clamping only the panel's own bounds let a wide drag squeeze it to a
    // sliver, and the toolbar collided with the tab strip
    const room = (el.parentElement?.getBoundingClientRect().width ?? Infinity) - keepForRest
    const ceiling = Math.max(min, Math.min(max, room))
    const move = (ev: PointerEvent) => {
      // the panel is on the right, so dragging left widens it
      setW(Math.min(ceiling, Math.max(min, startW - (ev.clientX - startX))))
    }
    const up = () => {
      setDragging(false)
      el.releasePointerCapture(e.pointerId)
      el.removeEventListener('pointermove', move)
      el.removeEventListener('pointerup', up)
      setW(cur => { try { localStorage.setItem(key, String(cur)) } catch { /* private */ }
                    return cur })
    }
    el.addEventListener('pointermove', move)
    el.addEventListener('pointerup', up)
  }, [w, key, min, max])
  return { w, setW, dragging, onPointerDown }
}
