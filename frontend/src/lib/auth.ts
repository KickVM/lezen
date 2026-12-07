import "server-only";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

export type CurrentUser = { id: string; email: string; name: string };

const backend = () => process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8000";

/** De ingelogde gebruiker volgens de backend, of null. Server-side. */
export async function getCurrentUser(): Promise<CurrentUser | null> {
  const store = await cookies();
  const header = store
    .getAll()
    .map(({ name, value }) => `${name}=${value}`)
    .join("; ");
  if (!header) return null;
  try {
    const response = await fetch(`${backend()}/api/auth/me`, {
      headers: { Cookie: header, Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) return null;
    const user = (await response.json()) as CurrentUser;
    return user?.id ? user : null;
  } catch {
    return null;
  }
}

/** Pagina's voor ingelogde gebruikers: stuurt anders door naar /inloggen (of `loginPath`). */
export async function requireUser(loginPath = "/inloggen"): Promise<CurrentUser> {
  const user = await getCurrentUser();
  if (!user) redirect(loginPath);
  return user;
}
