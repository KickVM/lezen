/**
 * Leesweergave: tekstgrootte en letter van de artikeltekst in de lezer, per apparaat bewaard in
 * localStorage (net als het thema). Een klein script in <head> zet de keuze vóór de eerste render
 * als data-attributen op <html>, zodat de tekst niet verspringt.
 */

export type TextSize = "s" | "m" | "l" | "xl";
export type ReaderFont = "sans" | "serif";
export type ReaderPrefs = { size: TextSize; font: ReaderFont };

export const TEXT_SIZE_KEY = "lezen-tekstgrootte";
export const READER_FONT_KEY = "lezen-letter";
export const READER_EVENT = "lezen-leesweergave";

export const TEXT_SIZES: { value: TextSize; label: string; scale: number }[] = [
  { value: "s", label: "Klein", scale: 0.9 },
  { value: "m", label: "Normaal", scale: 1 },
  { value: "l", label: "Groot", scale: 1.15 },
  { value: "xl", label: "Extra groot", scale: 1.3 },
];

export const READER_FONTS: { value: ReaderFont; label: string }[] = [
  { value: "sans", label: "Schreefloos" },
  { value: "serif", label: "Met schreef" },
];

export const DEFAULT_READER_PREFS: ReaderPrefs = { size: "m", font: "sans" };

export function normalizeTextSize(value: unknown): TextSize {
  return value === "s" || value === "l" || value === "xl" ? value : "m";
}

export function normalizeReaderFont(value: unknown): ReaderFont {
  return value === "serif" ? "serif" : "sans";
}

/** De vergrotingsfactor voor een tekstgrootte (Normaal = 1). */
export function textScale(size: TextSize): number {
  return TEXT_SIZES.find((option) => option.value === size)?.scale ?? 1;
}

/** Eén stap groter of kleiner, begrensd tussen Klein en Extra groot. */
export function stepTextSize(size: TextSize, step: 1 | -1): TextSize {
  const index = TEXT_SIZES.findIndex((option) => option.value === size);
  const next = Math.min(TEXT_SIZES.length - 1, Math.max(0, (index < 0 ? 1 : index) + step));
  return TEXT_SIZES[next].value;
}

/** Draait vóór de eerste render; onbekende of ontbrekende waarden blijven de standaard. */
export const READER_SCRIPT = `(function(){var d=document.documentElement;try{var s=localStorage.getItem("${TEXT_SIZE_KEY}");if(s==="s"||s==="l"||s==="xl")d.dataset.readerSize=s;var f=localStorage.getItem("${READER_FONT_KEY}");if(f==="serif")d.dataset.readerFont=f}catch(e){}})();`;

export function readReaderPrefs(): ReaderPrefs {
  if (typeof document === "undefined") return DEFAULT_READER_PREFS;
  const data = document.documentElement.dataset;
  return { size: normalizeTextSize(data.readerSize), font: normalizeReaderFont(data.readerFont) };
}

/** Stabiele sleutel voor useSyncExternalStore (een object zou elke keer nieuw zijn). */
export function readReaderPrefsKey(): string {
  const prefs = readReaderPrefs();
  return `${prefs.size}:${prefs.font}`;
}

export function parseReaderPrefsKey(key: string): ReaderPrefs {
  const [size, font] = key.split(":");
  return { size: normalizeTextSize(size), font: normalizeReaderFont(font) };
}

function store(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* opslag niet beschikbaar: de keuze geldt dan alleen voor dit bezoek */
  }
}

export function applyReaderPrefs(prefs: Partial<ReaderPrefs>) {
  const data = document.documentElement.dataset;
  if (prefs.size !== undefined) {
    const size = normalizeTextSize(prefs.size);
    if (size === "m") delete data.readerSize;
    else data.readerSize = size;
    store(TEXT_SIZE_KEY, size === "m" ? null : size);
  }
  if (prefs.font !== undefined) {
    const font = normalizeReaderFont(prefs.font);
    if (font === "sans") delete data.readerFont;
    else data.readerFont = font;
    store(READER_FONT_KEY, font === "sans" ? null : font);
  }
  window.dispatchEvent(new Event(READER_EVENT));
}

/** Volgt wijzigingen in dit tabblad én in andere tabbladen (storage-event). */
export function subscribeReaderPrefs(callback: () => void) {
  const onStorage = (event: StorageEvent) => {
    if (event.key !== TEXT_SIZE_KEY && event.key !== READER_FONT_KEY && event.key !== null) return;
    const data = document.documentElement.dataset;
    const size = normalizeTextSize(event.key === null ? null : localStorage.getItem(TEXT_SIZE_KEY));
    const font = normalizeReaderFont(event.key === null ? null : localStorage.getItem(READER_FONT_KEY));
    if (size === "m") delete data.readerSize;
    else data.readerSize = size;
    if (font === "sans") delete data.readerFont;
    else data.readerFont = font;
    callback();
  };
  window.addEventListener(READER_EVENT, callback);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(READER_EVENT, callback);
    window.removeEventListener("storage", onStorage);
  };
}
