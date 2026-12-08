import { createContext, useContext } from 'react'

/** Whether the visitor is signed in, who they are, and how to ask them to sign in.
 *  Everything is readable by anyone; what changes a thing is the owner's or admin's.
 *  `mine(owner)` is that rule, for deciding which controls to draw. */
export const Session = createContext<{
  authed: boolean; admin: boolean; id: string | null; signIn: () => void
}>({ authed: false, admin: false, id: null, signIn: () => {} })
export const useSession = () => {
  const s = useContext(Session)
  return { ...s, mine: (owner?: string | null) => s.authed && (s.admin || (!!owner && owner === s.id)) }
}
