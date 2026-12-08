import { useEffect, useRef, useState } from 'react'
import { Unauthorized, api } from '../api'
import { exchangeGoogleCredential, googleClientId, setToken } from '../auth'

/** Google's own button, rendered by their script. We never see a password: what comes
 *  back is a signed one-time proof, which the server checks and exchanges for a
 *  login of its own. Whether that person may come in is the server's decision. */
function GoogleSignIn({ clientId, onDone }: { clientId: string; onDone: () => void }) {
  const box = useRef<HTMLDivElement>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    const script = document.createElement('script')
    script.src = 'https://accounts.google.com/gsi/client'
    script.async = true
    script.onload = () => {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const g = (window as any).google?.accounts?.id
      if (!g || !box.current) return
      g.initialize({
        client_id: clientId,
        callback: async (resp: { credential: string }) => {
          const r = await exchangeGoogleCredential(resp.credential)
          if (r.ok) onDone()
          else setError(r.invited
            ? 'Google did not accept that sign-in. Try again.'
            : `${r.email} cannot sign in here. Ask the owner about that address.`)
        },
      })
      g.renderButton(box.current, { theme: 'outline', size: 'large', text: 'signin_with' })
    }
    document.head.appendChild(script)
    return () => { script.remove() }
  }, [clientId, onDone])
  return (<>
    <div ref={box} />
    {error && <p className="err">{error}</p>}
  </>)
}

/** The gate.
 *
 *  Shown when `/v1` answers 401, not when a credential is merely absent: the server
 *  may want none, which is the normal local case, and asking there would be a wall in
 *  front of nothing. Google sign-in appears only if the server has it configured.
 */
export function SignInForm({ onDone }: { onDone: () => void }) {
  const [value, setValue] = useState('')
  const [error, setError] = useState<string | null>(null)
  // undefined until the server has said, so the token box never flashes in front of Google
  const [clientId, setClientId] = useState<string | null | undefined>(undefined)
  useEffect(() => { googleClientId().then(setClientId) }, [])
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setToken(value)
    try {
      await api.me()               // prove it before dismissing the gate
      onDone()
    } catch (err) {
      setToken('')                 // do not leave a bad token behind
      setError(err instanceof Unauthorized ? 'That token was rejected.'
                                           : String(err).slice(0, 140))
    }
  }
  return (
      <form onSubmit={submit}>
        {clientId === undefined ? null : clientId ? <>
          <h1>Sign in</h1>
          <p>Sign in with Google to build and keep your projects. Every account gets $1 of usage. Everything created here is public, so do not paste secrets.</p>
          <GoogleSignIn clientId={clientId} onDone={onDone} />
          <p className="or">No button? An ad or tracker blocker may be hiding Google&rsquo;s sign-in.</p>
        </> : <>
          {/* no Google on this server (local development): the token is the way in */}
          <h1>This platform needs a token</h1>
          <p>The value of <code>PLATFORM_API_TOKEN</code> on the server.</p>
          <input autoFocus type="password" value={value} placeholder="token"
                 onChange={e => { setValue(e.target.value); setError(null) }} />
          <button type="submit" disabled={!value.trim()}>Continue</button>
        </>}
        {error && <p className="err">{error}</p>}
        {/* before signing in, this is the only way to learn what the thing is */}
        <p><a href="/docs/">What is this? Read the documentation &rarr;</a></p>
      </form>
  )
}

/** The sign-in as a page, for the screens that have nothing to show without one. */
export function SignInPage({ onDone }: { onDone: () => void }) {
  return <div className="gate"><SignInForm onDone={onDone} /></div>
}

/** The sign-in as a small dialog over whatever the visitor was looking at. */
export function SignInDialog({ onDone, onClose }: { onDone: () => void; onClose: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    addEventListener('keydown', k)
    return () => removeEventListener('keydown', k)
  }, [onClose])
  return (
    <div className="dialog-back" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
      <div className="dialog"><SignInForm onDone={onDone} /></div>
    </div>
  )
}

