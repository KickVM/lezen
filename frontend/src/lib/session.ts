import { api, send } from "./api";

/** Beëindigt de sessie en gaat naar de inlogpagina. */
export async function logout(): Promise<void> {
  try {
    await api("/auth/logout", send("POST"));
  } catch {
    /* de sessie is dan al verlopen of de server is niet bereikbaar */
  }
  window.location.assign("/inloggen?uitgelogd=1");
}
