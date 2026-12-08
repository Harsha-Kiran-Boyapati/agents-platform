import { createContext, useContext } from 'react'

/** Whether the visitor is signed in, and how to ask them to. The home screen and the
 *  Builder landing page are open to everyone; what needs a person calls `signIn()`. */
export const Session = createContext<{ authed: boolean; signIn: () => void }>(
  { authed: false, signIn: () => {} })
export const useSession = () => useContext(Session)
