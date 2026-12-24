/**
 * Sneltoetsen voor de artikellijst op een computer (of tablet met toetsenbord). Puur, zodat
 * node-tests de toetsen zonder browser kunnen controleren. Teletekst heeft eigen toetsen
 * (cijfers, pijlen) en gebruikt deze niet.
 */
import { READING_VIEWS, type ReadingView } from "./reading.ts";

export type ShortcutCommand =
  | { type: "next" }
  | { type: "previous" }
  | { type: "open" }
  | { type: "save" }
  | { type: "read" }
  | { type: "search" }
  | { type: "refresh" }
  | { type: "help" }
  | { type: "view"; view: ReadingView };

export type KeyInput = {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  defaultPrevented?: boolean;
  isComposing?: boolean;
};

/** De lijst in de hulp, in deze volgorde. */
export const SHORTCUT_HELP: { keys: string[]; label: string }[] = [
  { keys: ["j"], label: "Volgend artikel" },
  { keys: ["k"], label: "Vorig artikel" },
  { keys: ["o", "Enter"], label: "Artikel openen" },
  { keys: ["s"], label: "Later lezen aan of uit" },
  { keys: ["m"], label: "Gelezen aan of uit" },
  { keys: ["/"], label: "Zoeken" },
  { keys: ["r"], label: "Nu verversen" },
  { keys: ["1", "–", "7"], label: READING_VIEWS.map(([, label]) => label).join(", ") },
  { keys: ["?"], label: "Deze sneltoetsen tonen" },
  { keys: ["Esc"], label: "Lezer of venster sluiten" },
];

/** Sneltoetsen in de geopende lezer (ook in de hulp). */
export const READER_SHORTCUT_HELP: { keys: string[]; label: string }[] = [
  { keys: ["n"], label: "Volgende verhaal" },
  { keys: ["s"], label: "Later lezen aan of uit" },
  { keys: ["m"], label: "Gelezen aan of uit" },
];

export type ReaderCommand = { type: "next" } | { type: "save" } | { type: "read" };

/**
 * Sneltoetsen in de lezer: n volgende verhaal, s Later lezen, m Gelezen. Dezelfde regels als in de
 * lijst: niet met Ctrl/Cmd/Alt, niet tijdens typen en niet als iets anders de toets al afhandelde.
 */
export function readerCommand(event: KeyInput, target?: unknown): ReaderCommand | null {
  if (event.defaultPrevented || event.isComposing) return null;
  if (event.ctrlKey || event.metaKey || event.altKey) return null;
  if (isTypingTarget(target)) return null;
  switch (event.key) {
    case "n":
      return { type: "next" };
    case "s":
      return { type: "save" };
    case "m":
      return { type: "read" };
  }
  return null;
}

/** Typt de gebruiker ergens in (veld, keuzelijst, bewerkbare tekst)? Dan zijn letters gewoon tekst. */
export function isTypingTarget(target: unknown): boolean {
  if (!target || typeof target !== "object") return false;
  const element = target as { tagName?: string; isContentEditable?: boolean; type?: string };
  if (element.isContentEditable) return true;
  const tag = (element.tagName ?? "").toUpperCase();
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag !== "INPUT") return false;
  // Knoppen en vinkjes zijn geen tekstinvoer.
  return !["button", "checkbox", "radio", "submit", "reset", "range", "color", "file"].includes(
    (element.type ?? "text").toLowerCase(),
  );
}

/**
 * Welke opdracht hoort bij deze toets? null bij een toets met Ctrl/Cmd/Alt (browsersneltoetsen
 * blijven werken), tijdens typen, of als iets anders de toets al afhandelde.
 * Enter op een artikel opent dat al vanzelf (knop of link) en hoeft hier niet.
 */
export function shortcutCommand(event: KeyInput, target?: unknown): ShortcutCommand | null {
  if (event.defaultPrevented || event.isComposing) return null;
  if (event.ctrlKey || event.metaKey || event.altKey) return null;
  if (isTypingTarget(target)) return null;
  switch (event.key) {
    case "j":
      return { type: "next" };
    case "k":
      return { type: "previous" };
    case "o":
      return { type: "open" };
    case "s":
      return { type: "save" };
    case "m":
      return { type: "read" };
    case "/":
      return { type: "search" };
    case "r":
      return { type: "refresh" };
    case "?":
      return { type: "help" };
  }
  if (/^[1-9]$/.test(event.key)) {
    const entry = READING_VIEWS[Number(event.key) - 1];
    return entry ? { type: "view", view: entry[0] } : null;
  }
  return null;
}

/** De volgende positie in een lijst van `count` artikelen; zonder huidige positie de eerste of laatste. */
export function moveIndex(current: number, count: number, step: 1 | -1): number {
  if (count <= 0) return -1;
  if (current < 0 || current >= count) return step === 1 ? 0 : count - 1;
  return Math.min(count - 1, Math.max(0, current + step));
}
