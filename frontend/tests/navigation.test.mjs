import test from "node:test";
import assert from "node:assert/strict";
import { READING_VIEWS } from "../src/lib/reading.ts";
import { activeNavId, headerLinks, navItems, navShouldHide, viewHref } from "../src/lib/navigation.ts";

test("de ondernavigatie bevat de zes leesweergaven in vaste volgorde, zonder Instellingen", () => {
  const items = navItems();
  assert.equal(items.length, READING_VIEWS.length - 1);
  assert.equal(items.length, 6);
  assert.deepEqual(
    items.map((item) => item.label),
    ["Voor jou", "Nieuwste", "Sport", "Per krant", "Later lezen", "Teletekst"],
  );
  assert.equal(items[2].href, "/?tab=sport");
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

test("Teletekst is in elk thema een zwart scherm met de klassieke teletekstkleuren", async () => {
  const { readFile } = await import("node:fs/promises");
  const css = await readFile(new URL("../src/app/globals.css", import.meta.url), "utf8");
  const reading = await readFile(new URL("../src/app/reading.css", import.meta.url), "utf8");
  const light = css.slice(css.indexOf(":root {"), css.indexOf(':root[data-theme="dark"]'));
  const themes = css.slice(css.indexOf(':root[data-theme="dark"]'), css.indexOf("/* Basis */"));
  const colours = { black: "000000", white: "ffffff", yellow: "ffff00", cyan: "00ffff", green: "00ff00", magenta: "ff00ff", red: "ff0000", blue: "0000ff" };
  for (const [name, hex] of Object.entries(colours)) assert.match(light, new RegExp(`--tt-${name}:\\s*#${hex}`));
  assert.match(light, /--tt-bg:\s*var\(--tt-black\)/);
  // Het donkere en het systeemthema overschrijven de Teletekst-tokens niet: altijd zwart.
  assert.doesNotMatch(themes, /--tt-/);
  assert.match(css, /@font-face\s*\{[^}]*"Bedstead"[^}]*\/fonts\/bedstead\.woff2/);
  // De Teletekst-stijlen gebruiken alleen tokens, geen vaste kleuren, en schalen 40 kolommen naar de breedte.
  const start = reading.search(/\/\*\r?\n \* Teletekst-weergave/);
  assert.ok(start >= 0, "reading.css bevat het blok Teletekst-weergave");
  const teletext = reading.slice(start);
  assert.doesNotMatch(teletext, /#[0-9a-fA-F]{3,6}\b/);
  assert.match(teletext, /min-height:\s*var\(--tap\)/);
  assert.match(teletext, /100cqi \/ 40/);
});

test("de ondernavigatie hangt direct onder body en het document scrolt zelf", async () => {
  const { readFile } = await import("node:fs/promises");
  const nav = await readFile(new URL("../src/components/mobile-nav.tsx", import.meta.url), "utf8");
  const css = await readFile(new URL("../src/app/globals.css", import.meta.url), "utf8");
  const reading = await readFile(new URL("../src/app/reading.css", import.meta.url), "utf8");
  assert.match(nav, /createPortal\([\s\S]*document\.body/);
  const body = css.match(/\nbody\s*\{[^}]*\}/)[0];
  const html = css.match(/\nhtml\s*\{[^}]*\}/)[0];
  for (const block of [body, html]) {
    assert.doesNotMatch(block, /\boverflow(-x|-y)?:|\s(min-|max-)?height:|transform|filter|contain|will-change/);
  }
  assert.doesNotMatch(css + reading, /-webkit-overflow-scrolling/);
  const navBlock = css.match(/\.mobile-nav\s*\{\s*position:\s*fixed;[^}]*\}/)[0];
  assert.match(navBlock, /inset-inline:\s*0/);
  assert.match(navBlock, /bottom:\s*0/);
  assert.match(navBlock, /env\(safe-area-inset-bottom/);
});

test("de ondernavigatie wijkt bij een open toetsenbord of ingezoomde pagina", () => {
  assert.equal(navShouldHide({ innerHeight: 664, height: 664, scale: 1 }), false);
  assert.equal(navShouldHide({ innerHeight: 664, height: 600, scale: 1 }), false);
  assert.equal(navShouldHide({ innerHeight: 664, height: 330, scale: 1 }), true);
  assert.equal(navShouldHide({ innerHeight: 664, height: 664, scale: 1.5 }), true);
});
