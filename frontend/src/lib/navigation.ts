/**
 * Hoofdnavigatie op de telefoon: de vijf leesweergaven en Instellingen in één
 * vaste ondernavigatie. Puur, zodat node-tests het zonder browser kunnen controleren.
 */
import { READING_VIEWS, isReadingView, type ReadingView } from "./reading.ts";

export type NavId = ReadingView | "instellingen";

export type NavItem = { id: NavId; label: string; href: string };

/** Adres van een leesweergave; "Voor jou" is de standaard en heeft geen ?tab=. */
export function viewHref(view: ReadingView): string {
  return view === "foryou" ? "/" : `/?tab=${view}`;
}

/** De zes bestemmingen van de ondernavigatie, in vaste volgorde. */
export function navItems(): NavItem[] {
  return [
    ...READING_VIEWS.map(([id, label]) => ({ id, label, href: viewHref(id) })),
    { id: "instellingen" as const, label: "Instellingen", href: "/instellingen" },
  ];
}

/** Welke bestemming actief is voor dit pad en deze ?tab=-waarde (null buiten de hoofdpagina's). */
export function activeNavId(pathname: string, tab: string | null | undefined): NavId | null {
  if (pathname === "/") return isReadingView(tab ?? undefined) ? (tab as ReadingView) : "foryou";
  if (pathname === "/instellingen" || pathname.startsWith("/instellingen/")) return "instellingen";
  return null;
}
