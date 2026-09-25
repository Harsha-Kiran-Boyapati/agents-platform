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
