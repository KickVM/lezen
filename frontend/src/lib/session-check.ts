/**
 * Uitkomst van de sessiecontrole bij de backend (server-side, zie lib/auth.ts). Puur, zodat
 * node-tests de indeling zonder server kunnen controleren.
 *
 * Alleen een expliciete weigering (401/403) of geen sessiecookie betekent "niet ingelogd".
 * Een storing, time-out of onverwacht antwoord is "niet bereikbaar": dan toont Lezen een
 * herprobeerpagina in plaats van de lezer naar Inloggen te sturen.
 */
export type CurrentUser = { id: string; email: string; name: string };

export type SessionCheck =
  | { kind: "user"; user: CurrentUser }
  | { kind: "anonymous" }
  | { kind: "unavailable" };

/** Naam van de sessiecookie; gelijk aan `cookie_name` in de backend. */
export const SESSION_COOKIE = process.env.SESSION_COOKIE_NAME || "lezen_session";
/** Zo lang wacht de pagina op /api/auth/me voordat hij een storing toont. */
export const SESSION_TIMEOUT_MS = 5000;

/** Alleen de sessiecookie gaat naar de backend, niet de rest van de cookies. */
export function sessionCookieHeader(value: string | undefined): string | null {
  return value ? `${SESSION_COOKIE}=${value}` : null;
}

export function classifySession(status: number | null, body: unknown): SessionCheck {
  if (status === 401 || status === 403) return { kind: "anonymous" };
  if (status === null || status < 200 || status >= 300) return { kind: "unavailable" };
  const user = body as Partial<CurrentUser> | null;
  if (!user || typeof user.id !== "string" || !user.id) return { kind: "unavailable" };
  return {
    kind: "user",
    user: { id: user.id, email: String(user.email ?? ""), name: String(user.name ?? "") },
  };
}
