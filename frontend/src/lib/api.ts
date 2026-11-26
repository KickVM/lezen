/**
 * Dunne fetch-laag naar de Lezen-backend. Alle aanroepen gaan same-origin via
 * /api (Next.js rewrites), met de HttpOnly-sessiecookie.
 */

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

const FALLBACK = "Dit is niet gelukt. Probeer opnieuw.";
const INVALID = "Controleer de ingevulde gegevens.";

/** Haalt een nette, Nederlandstalige melding uit een backend-fout. */
export function errorMessage(payload: unknown, status = 0): string {
  if (payload && typeof payload === "object") {
    const { error, detail } = payload as { error?: { message?: unknown }; detail?: unknown };
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail)) return INVALID;
    if (typeof error?.message === "string" && error.message.trim()) return error.message;
  }
  if (status === 429) return "Te veel pogingen. Probeer het over een paar minuten opnieuw.";
  if (status >= 500) return "De server reageert niet goed. Probeer het later opnieuw.";
  return FALLBACK;
}

function onLoginPage(): boolean {
  return typeof window !== "undefined" && window.location.pathname.startsWith("/inloggen");
}

/** `send("POST", body)` geeft RequestInit met JSON-body en juiste headers. */
export function send(method: string, body?: unknown): RequestInit {
  const init: RequestInit = { method };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  return init;
}

export async function api<T = unknown>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      ...init,
      credentials: "include",
      headers: { Accept: "application/json", ...(init.headers ?? {}) },
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("Geen verbinding met de server. Controleer je internet.", 0);
  }
  if (response.status === 204) return undefined as T;
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith("/auth/login") && !onLoginPage()) {
      window.location.assign("/inloggen");
    }
    throw new ApiError(errorMessage(payload, response.status), response.status);
  }
  return payload as T;
}
