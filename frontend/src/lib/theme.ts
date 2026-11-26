/** Thema-instelling (licht, donker of volgens het systeem), bewaard in localStorage. */

export type Theme = "light" | "dark" | "system";

export const THEME_KEY = "lezen-theme";
export const THEME_EVENT = "lezen-theme-change";

export function normalizeTheme(value: unknown): Theme {
  return value === "light" || value === "dark" ? value : "system";
}

/** Draait vóór de eerste render, zodat er geen flits van het verkeerde thema is. */
export const THEME_SCRIPT = `(function(){var t="system";try{var v=localStorage.getItem("${THEME_KEY}");if(v==="light"||v==="dark")t=v}catch(e){}document.documentElement.dataset.theme=t})();`;

export function readTheme(): Theme {
  if (typeof document === "undefined") return "system";
  return normalizeTheme(document.documentElement.dataset.theme);
}

export function applyTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  try {
    if (theme === "system") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, theme);
  } catch {
    /* opslag niet beschikbaar: het thema geldt dan alleen voor dit bezoek */
  }
  window.dispatchEvent(new Event(THEME_EVENT));
}

export function subscribeTheme(callback: () => void) {
  window.addEventListener(THEME_EVENT, callback);
  window.addEventListener("storage", callback);
  return () => {
    window.removeEventListener(THEME_EVENT, callback);
    window.removeEventListener("storage", callback);
  };
}
