import { ApiError, api, send } from "./api.ts";

export const LOGOUT_FAILED =
  "Uitloggen is niet gelukt: de server gaf geen bevestiging. Controleer je verbinding en probeer het opnieuw.";

/**
 * Of het uitloggen vaststaat: de server bevestigde het (geen fout) of de sessie bestond al niet
 * meer (401). Bij een netwerkfout, storing of geweigerde herkomst kan de sessie nog geldig zijn.
 */
export function logoutConfirmed(error: unknown): boolean {
  return error === null || (error instanceof ApiError && error.status === 401);
}

/**
 * Beëindigt de sessie en gaat naar de inlogpagina. Zonder bevestiging blijft de pagina staan en
 * geeft de functie `false`, zodat je niet "Je bent uitgelogd" ziet terwijl de sessie nog bestaat.
 */
export async function logout(): Promise<boolean> {
  let error: unknown = null;
  try {
    await api("/auth/logout", send("POST"));
  } catch (caught) {
    error = caught;
  }
  if (!logoutConfirmed(error)) {
    window.alert(LOGOUT_FAILED);
    return false;
  }
  window.location.assign("/inloggen?uitgelogd=1");
  return true;
}
