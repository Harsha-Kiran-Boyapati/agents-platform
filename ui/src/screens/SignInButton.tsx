import { signOut } from '../auth'
import { useSession } from '../session'

/** The one control that changes with who is looking: top right, on every open screen. */
export function SignInButton({ className = 'btn' }: { className?: string }) {
  const { authed, signIn } = useSession()
  return authed
    ? <button className={className} onClick={signOut}>Sign out</button>
    : <button className={`${className} solid`} onClick={signIn}>Sign in</button>
}
