/**
 * Widget op het beginscherm (Scriptable): deep links naar een artikel en het script met het
 * juiste basisadres. Puur, zodat node-tests het zonder browser kunnen controleren.
 */

/** Zoekparameter waarmee een link uit de widget een artikel direct in de lezer opent. */
export const ARTICLE_PARAM = "artikel";

/** Adres van het Scriptable-script met een tekstlijst (frontend/public/widget). */
export const WIDGET_SCRIPT_PATH = "/widget/lezen-widget.js";

/** Adres van het Scriptable-script met fotokaarten van de twee bovenste artikelen. */
export const WIDGET_PHOTO_SCRIPT_PATH = "/widget/lezen-widget-nos.js";

/** Basisadres in het script dat Lezen bij "Script kopiëren" vervangt. */
export const WIDGET_SCRIPT_PLACEHOLDER = "https://jouw-node.voorbeeld.ts.net";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Het artikel-id uit `?artikel=`, of null als het geen geldig id is. */
export function articleParam(value: string | null | undefined): string | null {
  const id = (value ?? "").trim();
  return UUID.test(id) ? id.toLowerCase() : null;
}

/** Deep link naar een artikel in de lezer (dezelfde vorm als de backend `path` geeft). */
export function articleHref(id: string): string {
  return `/?${ARTICLE_PARAM}=${encodeURIComponent(id)}`;
}

/** Inlogpagina die na het inloggen het artikel opent; alleen een geldig id gaat mee. */
export function loginHref(article: string | null | undefined): string {
  const id = articleParam(article);
  return id ? `/inloggen?${ARTICLE_PARAM}=${id}` : "/inloggen";
}

/** Waarheen na het inloggen: het artikel uit de deep link of de startpagina. */
export function afterLoginHref(article: string | null | undefined): string {
  const id = articleParam(article);
  return id ? articleHref(id) : "/";
}

/** Zoekparameters zonder `artikel`, zodat sluiten of verversen de lezer niet opnieuw opent. */
export function withoutArticleParam(search: string): string {
  const params = new URLSearchParams(search);
  params.delete(ARTICLE_PARAM);
  const query = params.toString();
  return query ? `?${query}` : "";
}

/** Basisadres (schema + host) voor het script; null als het geen http(s)-adres is. */
export function scriptBaseUrl(origin: string): string | null {
  try {
    const url = new URL(origin);
    if (url.protocol !== "https:" && url.protocol !== "http:") return null;
    // Alleen een gewone host (letters, cijfers, punten, streepjes, eventueel IPv6 en poort).
    return /^https?:\/\/[a-z0-9.\-[\]:]+$/i.test(url.origin) ? url.origin : null;
  } catch {
    return null;
  }
}

/** Het Scriptable-script met het basisadres van deze Lezen ingevuld. */
export function fillWidgetScript(source: string, origin: string): string {
  const base = scriptBaseUrl(origin);
  const line = `const BASE_URL = ${JSON.stringify(WIDGET_SCRIPT_PLACEHOLDER)};`;
  if (!base) throw new Error("Ongeldig adres voor de widget.");
  if (!source.includes(line)) throw new Error("Het widgetscript heeft een onverwachte vorm.");
  return source.replace(line, `const BASE_URL = ${JSON.stringify(base)};`);
}
