import test from "node:test";
import assert from "node:assert/strict";
import { itemDate } from "../src/lib/format.ts";
import { ApiError, errorMessage, send } from "../src/lib/api.ts";
import { THEME_KEY, THEME_SCRIPT, normalizeTheme } from "../src/lib/theme.ts";

test("itemDate toont een Nederlandse datum in Europe/Amsterdam", () => {
  // 23 nov 2026 08:05 UTC is 09:05 in Amsterdam (wintertijd).
  assert.match(itemDate("2026-11-23T08:05:00Z"), /^23 nov\.? 2026,? 09:05$/);
  // 30 jun 2026 22:30 UTC is 1 jul 00:30 in Amsterdam (zomertijd).
  assert.match(itemDate("2026-06-30T22:30:00Z"), /^1 jul\.? 2026,? 00:30$/);
});

test("itemDate geeft een lege tekst bij een ontbrekende of ongeldige datum", () => {
  assert.equal(itemDate(""), "");
  assert.equal(itemDate(null), "");
  assert.equal(itemDate(undefined), "");
  assert.equal(itemDate("geen datum"), "");
});

test("send zet methode, JSON-body en content-type", () => {
  const init = send("POST", { email: "lezer@voorbeeld.nl", aan: true });
  assert.equal(init.method, "POST");
  assert.deepEqual(init.headers, { "Content-Type": "application/json" });
  assert.deepEqual(JSON.parse(init.body), { email: "lezer@voorbeeld.nl", aan: true });
});

test("send zonder body stuurt alleen de methode mee", () => {
  assert.deepEqual(send("DELETE"), { method: "DELETE" });
  assert.deepEqual(send("PUT", null).method, "PUT");
});

test("errorMessage haalt de melding uit het foutformaat van de backend", () => {
  assert.equal(errorMessage({ detail: "Je huidige wachtwoord klopt niet.", error: { message: "x" } }, 400), "Je huidige wachtwoord klopt niet.");
  assert.equal(errorMessage({ error: { message: "Verzoek mislukt." } }, 400), "Verzoek mislukt.");
  assert.equal(errorMessage({ detail: [{ msg: "te kort" }], error: { message: "Verzoek mislukt." } }, 422), "Controleer de ingevulde gegevens.");
  assert.match(errorMessage(null, 429), /Te veel pogingen/);
  assert.match(errorMessage(null, 502), /server/);
  assert.equal(errorMessage(null, 400), "Dit is niet gelukt. Probeer opnieuw.");
});

test("ApiError bewaart de statuscode", () => {
  const error = new ApiError("Niet ingelogd.", 401);
  assert.equal(error.status, 401);
  assert.equal(error.message, "Niet ingelogd.");
  assert.ok(error instanceof Error);
});

test("thema: onbekende waarden vallen terug op systeem en het script leest de juiste sleutel", () => {
  assert.equal(normalizeTheme("dark"), "dark");
  assert.equal(normalizeTheme("light"), "light");
  assert.equal(normalizeTheme("paars"), "system");
  assert.equal(normalizeTheme(undefined), "system");
  assert.equal(THEME_KEY, "lezen-theme");
  assert.ok(THEME_SCRIPT.includes('localStorage.getItem("lezen-theme")'));
  assert.ok(THEME_SCRIPT.includes("document.documentElement.dataset.theme"));
});
