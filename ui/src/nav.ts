import { useEffect, useState } from 'react'

/** Real paths for the product screens (/builder, /builder/<session>). The
 *  console keeps its hash routes; the two never mix, because the server answers
 *  /builder/* with the same page and each router reads only its own part. */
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
  history.pushState(null, '', path)
  dispatchEvent(new PopStateEvent('popstate'))
}
