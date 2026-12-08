/**
 * The token gate, showcase grade.
 *
 * `/v1` may require a bearer token (PLATFORM_API_TOKEN on the server). Two
 * transports need it and they cannot share one mechanism: `fetch` sends a header,
 * and `EventSource` cannot send headers at all. So the token goes in a
 * same-origin `SameSite=Strict` cookie as well, which the stream sends
 * automatically.
 *
 * Stored in localStorage so a reload does not ask again, and mirrored into the
 * cookie on every load because a cookie can expire while localStorage does not.
 *
 * This is a gate, not a session system. A real one gets short-lived tokens, a
 * CSRF token of its own, and an identity behind it -- see the FE auth discussion
 * before building on this.
 */
const KEY = 'platform_token';

export function token(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;   // private mode, blocked storage: fall back to asking
  }
}

export function setToken(value: string) {
  const v = value.trim();
  try {
    if (v) localStorage.setItem(KEY, v);
    else localStorage.removeItem(KEY);
  } catch { /* the cookie below still works for this tab */ }
  // Max-Age rather than a session cookie, so a reload keeps working. Strict,
  // because the whole point is that another site cannot drive this API with the
  // browser's own credential.
  document.cookie = v
    ? `${KEY}=${encodeURIComponent(v)}; Path=/; SameSite=Strict; Max-Age=604800`
    : `${KEY}=; Path=/; SameSite=Strict; Max-Age=0`;
}

/** Mirror whatever is stored into the cookie. Called once at startup. */
export function syncCookie() {
  const t = token();
  if (t) setToken(t);
}

export function authHeaders(): Record<string, string> {
  const t = token();
  return t ? { authorization: `Bearer ${t}` } : {};
}

/** The Google client id, if the server has Google sign-in configured. Public by
 *  design -- the button needs it -- and null on any failure, so a server without
 *  Google (the local case) just shows the token form. */
export async function googleClientId(): Promise<string | null> {
  try {
    const r = await fetch('/auth/config');
    return r.ok ? ((await r.json()).google_client_id ?? null) : null;
  } catch {
    return null;
  }
}

/** Hand Google's one-time proof to the server, which checks it and, if that address
 *  was invited, sets the login cookie. `invited: false` is not an error: it is a real
 *  Google account that nobody has let in, and the page says so. */
export async function exchangeGoogleCredential(credential: string):
    Promise<{ ok: true } | { ok: false; invited: boolean; email?: string }> {
  const r = await fetch('/auth/google', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ credential }),
  });
  if (r.ok) {
    setToken('');                 // a stale pasted token would outrank the new login
    return { ok: true };
  }
  const body = await r.json().catch(() => ({}));
  return { ok: false, invited: r.status !== 403, email: body.email };
}

/** End the login on the server -- the cookie is HttpOnly, so only the server can --
 *  forget any pasted token, and start over at the gate. */
export async function signOut() {
  try { await fetch('/auth/logout', { method: 'POST' }); } catch { /* still forget locally */ }
  setToken('');
  location.assign('/');          // home, not a reload that keeps a #/platform/sessions left in the address
}
