/**
 * Server-side web sign-in (central AUTH_WEB_LOGIN=server, docs/WEB_SERVER_LOGIN_PLAN.md): which central signs
 * this browser in with its HttpOnly cookie, and the fetch options calls to it need. No imports (unit-tested alone).
 */

let cookieCentral: string | null = null

/** Set by AuthProvider from /auth/config (null = token sign-in, or sign-in off). */
export function setCookieCentral(centralUrl: string | null): void {
  cookieCentral = centralUrl ? centralUrl.replace(/\/+$/, "") : null
}

/** Is `url` on the central that signs in with a cookie? */
export function usesCookie(url: string): boolean {
  return !!cookieCentral && (url === cookieCentral || url.startsWith(cookieCentral + "/"))
}

/** fetch options for a call to `url` on central: the cookie, and the CSRF header central wants on writes. */
export function centralInit(url: string): { credentials?: RequestCredentials; headers: Record<string, string> } {
  return usesCookie(url) ? { credentials: "include", headers: { "X-Requested-With": "fetch" } } : { headers: {} }
}
