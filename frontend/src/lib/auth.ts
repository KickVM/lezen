import "server-only";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import {
  SESSION_COOKIE,
  SESSION_TIMEOUT_MS,
  classifySession,
  sessionCookieHeader,
  type CurrentUser,
  type SessionCheck,
} from "./session-check.ts";

export type { CurrentUser } from "./session-check.ts";

const backend = () => process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8000";

/** Vraagt de backend wie er ingelogd is. Server-side; stuurt alleen de sessiecookie mee. */
export async function checkSession(): Promise<SessionCheck> {
  const store = await cookies();
  const header = sessionCookieHeader(store.get(SESSION_COOKIE)?.value);
  if (!header) return { kind: "anonymous" };
  try {
    const response = await fetch(`${backend()}/api/auth/me`, {
      headers: { Cookie: header, Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(SESSION_TIMEOUT_MS),
    });
    const body = response.ok ? await response.json().catch(() => null) : null;
    return classifySession(response.status, body);
  } catch {
    return classifySession(null, null);
  }
}

/** De ingelogde gebruiker, of null (ook als de backend niet bereikbaar is). */
export async function getCurrentUser(): Promise<CurrentUser | null> {
  const session = await checkSession();
  return session.kind === "user" ? session.user : null;
}

/**
 * Pagina's voor ingelogde gebruikers. Niet ingelogd: door naar /inloggen (of `loginPath`).
 * Backend onbereikbaar: null, zodat de pagina <ServiceUnavailable /> toont in plaats van de
 * lezer onterecht uit te loggen.
 */
export async function requireUser(loginPath = "/inloggen"): Promise<CurrentUser | null> {
  const session = await checkSession();
  if (session.kind === "anonymous") redirect(loginPath);
  return session.kind === "user" ? session.user : null;
}

/** Of de inlogpagina de knop voor Bonkbox Start toont (backend ingesteld en Start bereikbaar). */
export async function ssoAvailable(): Promise<boolean> {
  try {
    const response = await fetch(`${backend()}/api/auth/sso/status`, {
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    if (!response.ok) return false;
    const body = (await response.json()) as { available?: unknown };
    return body.available === true;
  } catch {
    return false;
  }
}
