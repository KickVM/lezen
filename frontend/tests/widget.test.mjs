import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  ARTICLE_PARAM,
  WIDGET_SCRIPT_PLACEHOLDER,
  afterLoginHref,
  articleHref,
  articleParam,
  fillWidgetScript,
  loginHref,
  scriptBaseUrl,
  withoutArticleParam,
} from "../src/lib/widget.ts";

const ID = "3f2b8c1e-5d4a-4b6f-9a7e-1c2d3e4f5a6b";
const script = readFileSync(new URL("../public/widget/lezen-widget.js", import.meta.url), "utf8");
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;

test("de deep link uit de widget opent alleen een geldig artikel-id", () => {
  assert.equal(ARTICLE_PARAM, "artikel");
  assert.equal(articleHref(ID), `/?artikel=${ID}`);
  assert.equal(articleParam(ID), ID);
  assert.equal(articleParam(` ${ID.toUpperCase()} `), ID);
  for (const value of [null, undefined, "", "abc", `${ID}x`, "../instellingen", "//voorbeeld.nl"]) {
    assert.equal(articleParam(value), null, String(value));
  }
});

test("na inloggen gaat een deep link naar het artikel, nooit naar een ander adres", () => {
  assert.equal(loginHref(ID), `/inloggen?artikel=${ID}`);
  assert.equal(loginHref("https://kwaad.voorbeeld"), "/inloggen");
  assert.equal(loginHref(null), "/inloggen");
  assert.equal(afterLoginHref(ID), `/?artikel=${ID}`);
  assert.equal(afterLoginHref("//kwaad.voorbeeld"), "/");
  assert.equal(afterLoginHref(undefined), "/");
});

test("na openen verdwijnt ?artikel= uit het adres, andere parameters blijven", () => {
  assert.equal(withoutArticleParam(`?artikel=${ID}`), "");
  assert.equal(withoutArticleParam(`?tab=latest&artikel=${ID}`), "?tab=latest");
  assert.equal(withoutArticleParam("?tab=sport"), "?tab=sport");
});

test("het script krijgt het basisadres van deze Lezen", () => {
  const filled = fillWidgetScript(script, "https://lezen.voorbeeld.ts.net/instellingen?x=1");
  assert.match(filled, /const BASE_URL = "https:\/\/lezen\.voorbeeld\.ts\.net";/);
  assert.ok(!filled.includes(WIDGET_SCRIPT_PLACEHOLDER));
  assert.equal(filled.length, script.length - WIDGET_SCRIPT_PLACEHOLDER.length + "https://lezen.voorbeeld.ts.net".length);
  // Aanhalingstekens in een adres kunnen het script niet breken.
  assert.equal(scriptBaseUrl('https://a.voorbeeld"x'), null);
  assert.equal(scriptBaseUrl("javascript:alert(1)"), null);
  assert.equal(scriptBaseUrl("http://127.0.0.1:3100/"), "http://127.0.0.1:3100");
  assert.throws(() => fillWidgetScript(script, "ftp://voorbeeld.nl"));
  assert.throws(() => fillWidgetScript("const BASE_URL = 1;", "https://voorbeeld.nl"));
});

test("het script is geldige JavaScript (Scriptable: top-level await) en zonder echte gegevens", () => {
  // Alleen parsen: de functie wordt niet uitgevoerd.
  assert.doesNotThrow(() => new AsyncFunction(fillWidgetScript(script, "https://lezen.voorbeeld.ts.net")));
  assert.match(script, /Keychain\.set\(/);
  assert.match(script, /refreshAfterDate/);
  assert.match(script, /FileManager\.local\(\)/);
  assert.match(script, /Geen verbinding met Lezen – staat Tailscale aan\?/);
  assert.match(script, /Authorization: "Bearer " \+ token/);
  assert.match(script, /small: 2, medium: 4, large: 6, extraLarge: 8/);
  assert.doesNotMatch(script, /lzw_[A-Za-z0-9_-]{8,}/);
});

test("de kopie in docs is gelijk aan het script in de app", () => {
  const docs = readFileSync(new URL("../../docs/scriptable/lezen-widget.js", import.meta.url), "utf8");
  assert.equal(docs, script);
});
