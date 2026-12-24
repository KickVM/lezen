/**
 * Verder lezen waar je was: per apparaat onthoudt Lezen hoe ver je in een lang artikel kwam
 * (localStorage, alleen artikel-id, verhouding en tijd). Puur waar het kan, zodat node-tests het
 * zonder browser controleren; lezen en schrijven van localStorage vangen fouten zelf af.
 */

export const POSITION_KEY = "lezen-positie";
/** Pas vanaf hier is er iets om naar terug te gaan. */
export const POSITION_MIN = 0.1;
/** Vanaf hier is het artikel zo goed als uit: niets bewaren. */
export const POSITION_MAX = 0.92;
export const POSITION_LIMIT = 60;
export const POSITION_KEEP_MS = 14 * 24 * 60 * 60 * 1000;

export type Positions = Record<string, { f: number; t: number }>;

/** Bewaarde posities uit localStorage-tekst; alles wat niet klopt valt weg. */
export function parsePositions(raw: string | null | undefined): Positions {
  if (!raw) return {};
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return {};
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) return {};
  const result: Positions = {};
  for (const [id, value] of Object.entries(data as Record<string, unknown>)) {
    if (!value || typeof value !== "object") continue;
    const { f, t } = value as { f?: unknown; t?: unknown };
    if (typeof f === "number" && typeof t === "number" && f > 0 && f < 1 && Number.isFinite(t) && id.length <= 64) {
      result[id] = { f, t };
    }
  }
  return result;
}

/**
 * Nieuwe posities na het sluiten van een artikel. Begin of (bijna) einde: vergeten. Oude posities
 * (14 dagen) en alles boven de 60 nieuwste vallen weg.
 */
export function rememberPosition(positions: Positions, id: string, fraction: number, now: number): Positions {
  const next: Positions = {};
  for (const [key, value] of Object.entries(positions)) {
    if (key !== id && now - value.t < POSITION_KEEP_MS) next[key] = value;
  }
  if (Number.isFinite(fraction) && fraction >= POSITION_MIN && fraction <= POSITION_MAX) {
    next[id] = { f: Math.round(fraction * 1000) / 1000, t: now };
  }
  const newest = Object.entries(next).sort((a, b) => b[1].t - a[1].t).slice(0, POSITION_LIMIT);
  return Object.fromEntries(newest);
}

/** Waar je was in dit artikel, of null als er niets (recents) is bewaard. */
export function resumeFraction(positions: Positions, id: string, now: number): number | null {
  const found = positions[id];
  if (!found || now - found.t >= POSITION_KEEP_MS) return null;
  return found.f >= POSITION_MIN && found.f <= POSITION_MAX ? found.f : null;
}

/** "Verder lezen waar je was (45%)". */
export function resumeLabel(fraction: number): string {
  return `Verder lezen waar je was (${Math.round(fraction * 100)}%)`;
}

export function loadPositions(): Positions {
  try {
    return parsePositions(window.localStorage.getItem(POSITION_KEY));
  } catch {
    return {};
  }
}

export function savePosition(id: string, fraction: number): void {
  try {
    const next = rememberPosition(loadPositions(), id, fraction, Date.now());
    window.localStorage.setItem(POSITION_KEY, JSON.stringify(next));
  } catch {
    // Privémodus of geblokkeerde opslag: dan onthoudt Lezen de plek gewoon niet.
  }
}
