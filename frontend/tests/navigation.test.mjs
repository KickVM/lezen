import test from "node:test";
import assert from "node:assert/strict";
import { READING_VIEWS } from "../src/lib/reading.ts";
import { activeNavId, navItems, viewHref } from "../src/lib/navigation.ts";

test("de ondernavigatie bevat alle leesweergaven en Instellingen, in vaste volgorde", () => {
  const items = navItems();
  assert.equal(items.length, READING_VIEWS.length + 1);
  assert.deepEqual(
    items.map((item) => item.label),
    ["Voor jou", "Nieuwste", "Per krant", "Later lezen", "Gelezen", "Instellingen"],
  );
  assert.equal(items.at(-1).href, "/instellingen");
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
});
