import test from "node:test";
import assert from "node:assert/strict";
import { isStandaloneApp, ssoNotice, ssoStartHref } from "../src/lib/sso.ts";

test("de knop stuurt alleen interne paden mee", () => {
  assert.equal(ssoStartHref("/"), "/auth/sso/start");
  assert.equal(ssoStartHref("/?artikel=abc-1"), "/auth/sso/start?next=%2F%3Fartikel%3Dabc-1");
  for (const bad of ["//evil.example", "/\\evil.example", "https://evil.example", "evil"]) {
    assert.equal(ssoStartHref(bad), "/auth/sso/start", bad);
  }
});

test("meldingen na terugkeer van Start", () => {
  assert.match(ssoNotice("mislukt"), /niet gelukt/);
  assert.match(ssoNotice("geen-account"), /niet aan Lezen gekoppeld/);
  assert.match(ssoNotice("te-vaak"), /Te veel/);
  assert.match(ssoNotice("uit"), /niet beschikbaar/);
  assert.equal(ssoNotice(null), null);
  assert.equal(ssoNotice("<script>"), null);
});

test("in de beginscherm-app geen knop voor Start", () => {
  assert.equal(isStandaloneApp({ standalone: true }), true);
  assert.equal(isStandaloneApp({ matchMedia: () => ({ matches: true }) }), true);
  assert.equal(isStandaloneApp({ standalone: false, matchMedia: () => ({ matches: false }) }), false);
  assert.equal(isStandaloneApp({}), false);
});

test("te-vaak noemt de wachttijd uit ?wacht= en negeert onzin", () => {
  assert.match(ssoNotice("te-vaak", "3"), /over 3 minuten opnieuw/);
  assert.match(ssoNotice("te-vaak", "1"), /over een minuut opnieuw/);
  for (const bad of ["0", "-2", "61", "abc", "2.5", null]) {
    assert.match(ssoNotice("te-vaak", bad), /Wacht even/, String(bad));
  }
});
