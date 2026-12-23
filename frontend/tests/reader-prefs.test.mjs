import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import {
  READER_FONT_KEY,
  READER_SCRIPT,
  TEXT_SIZE_KEY,
  TEXT_SIZES,
  normalizeReaderFont,
  normalizeTextSize,
  parseReaderPrefsKey,
  stepTextSize,
  textScale,
} from "../src/lib/reader-prefs.ts";

test("onbekende waarden worden Normaal en schreefloos", () => {
  assert.equal(normalizeTextSize("xl"), "xl");
  assert.equal(normalizeTextSize("xxl"), "m");
  assert.equal(normalizeTextSize(null), "m");
  assert.equal(normalizeReaderFont("serif"), "serif");
  assert.equal(normalizeReaderFont("comic"), "sans");
  assert.deepEqual(parseReaderPrefsKey("l:serif"), { size: "l", font: "serif" });
  assert.deepEqual(parseReaderPrefsKey("rommel"), { size: "m", font: "sans" });
});

test("tekstgrootte stapt binnen Klein en Extra groot", () => {
  assert.deepEqual(TEXT_SIZES.map(({ label }) => label), ["Klein", "Normaal", "Groot", "Extra groot"]);
  assert.equal(stepTextSize("m", 1), "l");
  assert.equal(stepTextSize("xl", 1), "xl");
  assert.equal(stepTextSize("s", -1), "s");
  assert.equal(stepTextSize("l", -1), "m");
  assert.equal(textScale("m"), 1);
  assert.ok(textScale("s") < 1 && textScale("xl") > textScale("l"));
});

/** Draait het head-script met een nagemaakte document en opslag. */
function runScript(stored, { throws = false } = {}) {
  const dataset = {};
  const localStorage = {
    getItem(key) {
      if (throws) throw new Error("geblokkeerd");
      return stored[key] ?? null;
    },
  };
  new Function("document", "localStorage", READER_SCRIPT)({ documentElement: { dataset } }, localStorage);
  return dataset;
}

test("het head-script zet alleen geldige keuzes vóór de eerste render", () => {
  assert.deepEqual(runScript({ [TEXT_SIZE_KEY]: "xl", [READER_FONT_KEY]: "serif" }), {
    readerSize: "xl", readerFont: "serif",
  });
  assert.deepEqual(runScript({ [TEXT_SIZE_KEY]: "m" }), {});
  assert.deepEqual(runScript({ [TEXT_SIZE_KEY]: "<script>", [READER_FONT_KEY]: "x" }), {});
  // Geblokkeerde opslag (privévenster): geen fout, standaardweergave.
  assert.deepEqual(runScript({}, { throws: true }), {});
});

test("de stijlen schalen alleen de artikeltekst, met dezelfde factoren als de instelling", async () => {
  const css = await readFile(new URL("../src/app/reading.css", import.meta.url), "utf8");
  for (const { value, scale } of TEXT_SIZES) {
    if (value === "m") continue;
    assert.match(css, new RegExp(`data-reader-size="${value}"\\]\\s*\\{\\s*--reader-scale:\\s*${scale}\\b`));
  }
  assert.match(css, /data-reader-font="serif"\]\s*\{\s*--reader-font:\s*var\(--font-serif\)/);
  const text = css.match(/\n\.reading-article-text\s*\{[^}]*\}/)[0];
  assert.match(text, /font-size:\s*calc\(clamp\(1rem, 2\.5vw, 1\.125rem\) \* var\(--reader-scale\)\)/);
  assert.match(text, /font-family:\s*var\(--reader-font\)/);
  // Ook de telefoonregel (18px) schaalt mee; geen vaste lettergrootte voor de artikeltekst.
  for (const rule of css.matchAll(/\.reading-article-text\s*\{([^}]*)\}/g)) {
    const size = rule[1].match(/font-size:\s*([^;]+);/);
    if (size) assert.match(size[1], /var\(--reader-scale\)/, size[1]);
  }
  const layout = await readFile(new URL("../src/app/layout.tsx", import.meta.url), "utf8");
  assert.match(layout, /THEME_SCRIPT \+ READER_SCRIPT/);
});
