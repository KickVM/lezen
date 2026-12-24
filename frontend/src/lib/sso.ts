/**
 * Centrale login via Bonkbox Start (zie docs/LEZEN.md, *Centrale login*). Puur, zodat node-tests
 * de adressen en meldingen zonder browser kunnen controleren.
 */

/** Begin van de inlog via Start; `next` is het interne pad waarnaar je daarna terugkeert. */
export function ssoStartHref(next: string): string {
  const safe = next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\") ? next : "/";
  return safe === "/" ? "/auth/sso/start" : `/auth/sso/start?next=${encodeURIComponent(safe)}`;
}

/** "over 3 minuten" uit `?wacht=` (hele minuten, 1-60), anders null. */
function waitText(wait: string | null | undefined): string | null {
  const minutes = Number(wait);
  if (!Number.isInteger(minutes) || minutes < 1 || minutes > 60) return null;
  return minutes === 1 ? "over een minuut" : `over ${minutes} minuten`;
}

/** Melding op de inlogpagina na een terugkeer van Start (`?sso=…`, bij te-vaak ook `?wacht=`), of null. */
export function ssoNotice(reason: string | null | undefined, wait?: string | null): string | null {
  switch (reason) {
    case "mislukt":
      return "Inloggen via Bonkbox Start is niet gelukt. Probeer het opnieuw of log hieronder in.";
    case "geen-account":
      return "Dit Bonkbox-account is niet aan Lezen gekoppeld. Log hieronder in.";
    case "te-vaak": {
      // De limiet geldt per adres, ook voor het formulier hieronder.
      const when = waitText(wait);
      return when
        ? `Te veel pogingen achter elkaar. Probeer het ${when} opnieuw.`
        : "Te veel pogingen achter elkaar. Wacht even en probeer het opnieuw.";
    }
    case "uit":
      return "Inloggen via Bonkbox Start is nu niet beschikbaar. Log hieronder in.";
    default:
      return null;
  }
}

/**
 * Een web-app op het beginscherm van de iPhone heeft eigen cookies: een inlog via Start komt dan
 * in Safari terecht en niet in de app. Daar toont Lezen alleen het eigen formulier.
 */
export function isStandaloneApp(env: {
  standalone?: boolean;
  matchMedia?: (query: string) => { matches: boolean };
}): boolean {
  return Boolean(env.standalone) || Boolean(env.matchMedia?.("(display-mode: standalone)").matches);
}
