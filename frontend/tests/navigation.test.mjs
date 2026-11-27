import test from "node:test";
import assert from "node:assert/strict";
import { READING_VIEWS } from "../src/lib/reading.ts";
import { activeNavId, headerLinks, navItems, viewHref } from "../src/lib/navigation.ts";

test("de ondernavigatie bevat de zes leesweergaven in vaste volgorde, zonder Instellingen", () => {
  const items = navItems();
  assert.equal(items.length, READING_VIEWS.length);
  assert.equal(items.length, 6);
  assert.deepEqual(
    items.map((item) => item.label),
    ["Voor jou", "Teletekst", "Nieuwste", "Per krant", "Later lezen", "Gelezen"],
  );
  assert.equal(items[1].href, "/?tab=teletext");
  assert.ok(!items.some((item) => item.href === "/instellingen"));
});

test("de kop op een computer heeft Lezen, Teletekst en Instellingen met één actieve knop", () => {
  const labels = (pathname, tab) => headerLinks(pathname, tab).map((l) => [l.label, l.current]);
  assert.deepEqual(headerLinks("/", null).map((l) => [l.label, l.href]), [
    ["Lezen", "/"],
    ["Teletekst", "/?tab=teletext"],
    ["Instellingen", "/instellingen"],
  ]);
  assert.deepEqual(labels("/", null), [["Lezen", true], ["Teletekst", false], ["Instellingen", false]]);
  assert.deepEqual(labels("/", "latest"), [["Lezen", true], ["Teletekst", false], ["Instellingen", false]]);
  assert.deepEqual(labels("/", "teletext"), [["Lezen", false], ["Teletekst", true], ["Instellingen", false]]);
  assert.deepEqual(labels("/instellingen/lezen", null), [["Lezen", false], ["Teletekst", false], ["Instellingen", true]]);
  assert.deepEqual(labels("/inloggen", null), [["Lezen", false], ["Teletekst", false], ["Instellingen", false]]);
});

test("Voor jou heeft geen ?tab=, de andere weergaven wel", () => {
  assert.equal(viewHref("foryou"), "/");
  assert.equal(viewHref("saved"), "/?tab=saved");
  const hrefs = navItems().map((item) => item.href);
  assert.equal(new Set(hrefs).size, hrefs.length);
});

test("activeNavId kiest de juiste bestemming", () => {
  assert.equal(activeNavId("/", null), "foryou");
  assert.equal(activeNavId("/", "latest"), "latest");
  assert.equal(activeNavId("/", "onzin"), "foryou");
  assert.equal(activeNavId("/instellingen", null), "instellingen");
  assert.equal(activeNavId("/instellingen/lezen", "latest"), "instellingen");
  assert.equal(activeNavId("/inloggen", null), null);
});

test("elke bestemming is bij precies één adres actief", () => {
  for (const item of navItems()) {
    const url = new URL(item.href, "http://x");
    const active = activeNavId(url.pathname, url.searchParams.get("tab"));
    assert.equal(active, item.id);
  }
});

test("het viewport dekt het hele scherm (notch, home-indicator) en zoomt niet vast", async () => {
  const { readFile } = await import("node:fs/promises");
  const layout = await readFile(new URL("../src/app/layout.tsx", import.meta.url), "utf8");
  assert.match(layout, /viewportFit:\s*"cover"/);
  assert.match(layout, /width:\s*"device-width"/);
  assert.doesNotMatch(layout, /maximumScale|userScalable/);
});

test("de stijlen houden rekening met veilige randen, 16px-invoer en 44px-doelen", async () => {
  const { readFile } = await import("node:fs/promises");
  const css = await readFile(new URL("../src/app/globals.css", import.meta.url), "utf8");
  for (const edge of ["top", "right", "bottom", "left"]) assert.match(css, new RegExp(`env\\(safe-area-inset-${edge}`));
  assert.match(css, /--tap:\s*44px/);
  assert.match(css, /\(pointer: coarse\)[\s\S]*font-size:\s*1rem/);
  assert.match(css, /\.mobile-nav\s*\{[\s\S]*position:\s*fixed/);
  assert.match(css, /grid-template-columns:\s*repeat\(6,\s*minmax\(0,\s*1fr\)\)/);
});

test("Teletekst heeft licht en donker thema met eigen tokens", async () => {
  const { readFile } = await import("node:fs/promises");
  const css = await readFile(new URL("../src/app/globals.css", import.meta.url), "utf8");
  const reading = await readFile(new URL("../src/app/reading.css", import.meta.url), "utf8");
  const light = css.slice(css.indexOf(":root {"), css.indexOf(':root[data-theme="dark"]'));
  const dark = css.slice(css.indexOf(':root[data-theme="dark"]'), css.indexOf("@media (prefers-color-scheme: dark)"));
  const system = css.slice(css.indexOf("@media (prefers-color-scheme: dark)"), css.indexOf("/* Basis */"));
  for (const token of ["--tt-bg", "--tt-text", "--tt-bar-bg", "--tt-headline", "--tt-page-num"])
    for (const block of [light, dark, system]) assert.match(block, new RegExp(`${token}:`));
  assert.match(dark, /--tt-headline:\s*#ffe94d/);
  assert.match(dark, /--tt-page-num:\s*#4de8ff/);
  // De Teletekst-stijlen gebruiken alleen tokens, geen vaste kleuren.
  const teletext = reading.slice(reading.indexOf(".tt {"));
  assert.doesNotMatch(teletext, /#[0-9a-fA-F]{3,6}\b/);
  assert.match(teletext, /min-height:\s*var\(--tap\)/);
});
