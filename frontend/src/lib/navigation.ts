/**
 * Hoofdnavigatie: op de telefoon de zes leesweergaven in één vaste ondernavigatie (Instellingen
 * staat dan als knop in de kop), op een computer Lezen, Teletekst en Instellingen in de kop.
 * Puur, zodat node-tests het zonder browser kunnen controleren.
 */
import { READING_VIEWS, isReadingView, type ReadingView } from "./reading.ts";

export type NavId = ReadingView | "instellingen";

export type NavItem = { id: Exclude<ReadingView, "read">; label: string; href: string };

export const SETTINGS_HREF = "/instellingen";

/** id van de plek in de kop waar een pagina op de telefoon kleine acties (zoeken, verversen) zet. */
export const HEADER_SLOT_ID = "app-header-slot";

/**
 * Moet de ondernavigatie even weg? Bij een open schermtoetsenbord of ingezoomde pagina zou een
 * vaste onderbalk in iOS boven het toetsenbord of midden in beeld zweven.
 */
export function navShouldHide(viewport: { innerHeight: number; height: number; scale: number }): boolean {
  if (viewport.scale > 1.05) return true;
  return viewport.innerHeight - viewport.height > 150;
}

/** Adres van een leesweergave; "Voor jou" is de standaard en heeft geen ?tab=. */
export function viewHref(view: ReadingView): string {
  return view === "foryou" ? "/" : `/?tab=${view}`;
}

/** De zes leesweergaven van de ondernavigatie op de telefoon, in vaste volgorde. */
export function navItems(): NavItem[] {
  return READING_VIEWS
    .filter((entry): entry is [NavItem["id"], string] => entry[0] !== "read")
    .map(([id, label]) => ({ id, label, href: viewHref(id) }));
}

/** Welke bestemming actief is voor dit pad en deze ?tab=-waarde (null buiten de hoofdpagina's). */
export function activeNavId(pathname: string, tab: string | null | undefined): NavId | null {
  if (pathname === "/") return isReadingView(tab ?? undefined) ? (tab as ReadingView) : "foryou";
  if (pathname === SETTINGS_HREF || pathname.startsWith(`${SETTINGS_HREF}/`)) return "instellingen";
  return null;
}

export type HeaderLink = { key: "lezen" | "teletekst" | "instellingen"; label: string; href: string; current: boolean };

/** De drie knoppen in de kop op een computer; "Lezen" geldt voor alle weergaven behalve Teletekst. */
export function headerLinks(pathname: string, tab: string | null | undefined): HeaderLink[] {
  const active = activeNavId(pathname, tab);
  return [
    { key: "lezen", label: "Lezen", href: "/", current: active !== null && active !== "instellingen" && active !== "teletext" },
    { key: "teletekst", label: "Teletekst", href: viewHref("teletext"), current: active === "teletext" },
    { key: "instellingen", label: "Instellingen", href: SETTINGS_HREF, current: active === "instellingen" },
  ];
}
