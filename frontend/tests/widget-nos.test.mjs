import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fillWidgetScript } from "../src/lib/widget.ts";

const source = readFileSync(new URL("../public/widget/lezen-widget-nos.js", import.meta.url), "utf8");
const BASE = "https://lezen.voorbeeld.nl";
const TOKEN = "lzw_VOORBEELD_TOKEN_ALLEEN_VOOR_DE_TEST";
const ID_A = "3f2b8c1e-5d4a-4b6f-9a7e-1c2d3e4f5a6b";
const ID_B = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d";
const item = (id, title, image) => ({
  id,
  title,
  source: "Dagblad Voorbeeld",
  published_at: new Date(Date.now() - 14 * 60000).toISOString(),
  liveblog: false,
  others: 2,
  path: `/?artikel=${id}`,
  image_url: image,
});

class Stack {
  constructor() {
    this.children = [];
  }
  add(kind, extra = {}) {
    const node = Object.assign(new Stack(), { kind }, extra);
    this.children.push(node);
    return node;
  }
  addStack() {
    return this.add("stack");
  }
  addText(text) {
    return this.add("text", { text });
  }
  addSpacer() {
    return this.add("spacer");
  }
  setPadding() {}
  layoutVertically() {}
  centerAlignContent() {}
  all(kind) {
    return [this, ...this.children.flatMap((c) => c.all(kind))].filter((n) => n.kind === kind);
  }
}

/** Voert het Scriptable-script uit met nagemaakte Scriptable-klassen en geeft de widget terug. */
async function run({ family = "medium", routes, token = TOKEN, files = new Map() }) {
  const requests = [];
  let widget = null;
  let completed;
  const done = new Promise((resolve) => (completed = resolve));
  class Color {
    constructor(hex, alpha = 1) {
      Object.assign(this, { hex, alpha });
    }
    static dynamic(light, dark) {
      return { light, dark };
    }
  }
  class ListWidget extends Stack {
    constructor() {
      super();
      this.kind = "widget";
    }
  }
  class Request {
    constructor(url) {
      this.url = url;
      requests.push(this);
    }
    async load() {
      const route = routes(this.url, this);
      if (route instanceof Error) throw route;
      this.response = { statusCode: route.status };
      return route;
    }
    async loadString() {
      return (await this.load()).body;
    }
    async loadImage() {
      const route = await this.load();
      if (route.status !== 200) return null;
      return { size: { width: 1200, height: 675 } };
    }
  }
  const draws = [];
  class DrawContext {
    drawImageInRect(image, rect) {
      draws.push({ image, rect });
    }
    setFillColor() {}
    fillRect() {}
    getImage() {
      return { composed: true, size: this.size };
    }
  }
  const store = new Map(token ? [[`lezen-widget-code:${BASE}`, token]] : []);
  const scriptable = {
    config: { runsInWidget: true, widgetFamily: family },
    Color,
    ListWidget,
    Request,
    DrawContext,
    Size: class { constructor(width, height) { Object.assign(this, { width, height }); } },
    Rect: class { constructor(x, y, width, height) { Object.assign(this, { x, y, width, height }); } },
    Point: class { constructor(x, y) { Object.assign(this, { x, y }); } },
    LinearGradient: class {},
    Font: new Proxy({}, { get: (_, name) => (size) => ({ name, size }) }),
    Device: { screenSize: () => ({ width: 390, height: 844 }) },
    Keychain: {
      contains: (key) => store.has(key),
      get: (key) => store.get(key),
      set: (key, value) => store.set(key, value),
      remove: (key) => store.delete(key),
    },
    FileManager: {
      local: () => ({
        documentsDirectory: () => "/docs",
        joinPath: (a, b) => `${a}/${b}`,
        writeString: (path, text) => files.set(path, text),
        readString: (path) => files.get(path),
        fileExists: (path) => files.has(path),
        remove: (path) => files.delete(path),
      }),
    },
    Alert: class {},
    Script: { setWidget: (value) => (widget = value), complete: () => completed() },
  };
  const names = Object.keys(scriptable);
  const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
  await new AsyncFunction(...names, fillWidgetScript(source, BASE))(...names.map((n) => scriptable[n]));
  await done;
  return { widget, requests, draws, files };
}

const json = (items) => ({ status: 200, body: JSON.stringify({ items, generated_at: "2026-01-01T00:00:00Z" }) });
const cards = (widget) => widget.all("stack").filter((s) => s.url && s.url.includes("artikel="));

test("middel: twee fotokaarten met kop, bron en tijd en een link naar het artikel", async () => {
  const photoA = `/api/widget/voor-jou/${ID_A}/foto?v=abc`;
  const photoB = `/api/widget/voor-jou/${ID_B}/foto?v=def`;
  const { widget, requests } = await run({
    routes: (url) =>
      url.includes("/api/widget/voor-jou?limit=2")
        ? json([item(ID_A, "Kabinet valt over begroting", photoA), item(ID_B, "Haven breidt uit", photoB)])
        : { status: 200 },
  });
  assert.deepEqual(
    requests.map((r) => r.url),
    [`${BASE}/api/widget/voor-jou?limit=2`, `${BASE}${photoA}`, `${BASE}${photoB}`],
  );
  assert.ok(requests.every((r) => r.headers.Authorization === `Bearer ${TOKEN}`));
  assert.ok(requests.every((r) => r.timeoutInterval > 0 && r.timeoutInterval <= 15));
  const found = cards(widget);
  assert.deepEqual(found.map((c) => c.url), [`${BASE}/?artikel=${ID_A}`, `${BASE}/?artikel=${ID_B}`]);
  assert.ok(found.every((c) => c.backgroundImage?.composed && !c.backgroundGradient));
  const texts = found[0].all("text").map((t) => t.text);
  assert.deepEqual(texts, ["Kabinet valt over begroting", "Dagblad Voorbeeld · 14m +2"]);
  assert.equal(found[0].all("text")[0].lineLimit, 3);
  assert.equal(widget.all("stack").find((s) => s.url === `${BASE}/`).all("text")[0].text, "Lezen");
});

test("een artikel zonder foto of met een foto die niet laadt krijgt een donkere kaart", async () => {
  const broken = `/api/widget/voor-jou/${ID_B}/foto?v=def`;
  const { widget } = await run({
    family: "large",
    routes: (url) => {
      if (url.includes("/voor-jou?limit=2")) {
        return json([item(ID_A, "Zonder foto", null), item(ID_B, "Kapotte foto", broken)]);
      }
      return url.endsWith(broken) ? { status: 404 } : new Error("time-out");
    },
  });
  const found = cards(widget);
  assert.equal(found.length, 2);
  assert.ok(found.every((c) => c.backgroundGradient && !c.backgroundImage));
  assert.deepEqual(found.map((c) => c.all("text")[0].text), ["Zonder foto", "Kapotte foto"]);
});

test("een fotoadres buiten de widget-API krijgt de widgetcode nooit", async () => {
  const { requests, widget } = await run({
    routes: (url) =>
      url.includes("/voor-jou?limit=2")
        ? json([item(ID_A, "Kwaad adres", "https://kwaad.voorbeeld/foto.jpg")])
        : { status: 200 },
  });
  assert.equal(requests.length, 1);
  assert.equal(cards(widget).length, 1);
});

test("zonder widgetcode of met een ingetrokken code staat er een duidelijke melding", async () => {
  const none = await run({ token: "", routes: () => new Error("niet bellen") });
  assert.equal(none.requests.length, 0);
  assert.match(none.widget.all("text").map((t) => t.text).join(" "), /plak je widgetcode/);
  const revoked = await run({ routes: () => ({ status: 401, body: "{}" }) });
  assert.match(revoked.widget.all("text").map((t) => t.text).join(" "), /ongeldig of ingetrokken/);
  assert.equal(cards(revoked.widget).length, 0);
});

test("zonder verbinding blijven de laatst bekende artikelen staan", async () => {
  const files = new Map();
  const online = await run({
    files,
    routes: (url) => (url.includes("limit=2") ? json([item(ID_A, "Eerder opgehaald", null)]) : { status: 200 }),
  });
  assert.equal(cards(online.widget).length, 1);
  const offline = await run({ files, routes: () => new Error("offline") });
  assert.deepEqual(cards(offline.widget).map((c) => c.all("text")[0].text), ["Eerder opgehaald"]);
  const notes = offline.widget.all("text").map((t) => t.text);
  assert.ok(notes.some((text) => /^bijgewerkt \d\d:\d\d$/.test(text)));
  assert.ok(notes.includes("Geen verbinding met Lezen."));
  // Een ingetrokken code wist de bewaarde artikelen.
  const revoked = await run({ files, routes: () => ({ status: 401, body: "{}" }) });
  assert.equal(files.size, 0);
  assert.equal(cards(revoked.widget).length, 0);
});

test("klein toont het eerste artikel als hele widget", async () => {
  const { widget } = await run({
    family: "small",
    routes: (url) => (url.includes("limit=2") ? json([item(ID_A, "Eerste", null)]) : { status: 200 }),
  });
  assert.equal(widget.url, `${BASE}/?artikel=${ID_A}`);
  assert.ok(widget.backgroundGradient);
});

test("het script is geldige JavaScript en bevat geen echte gegevens", () => {
  assert.doesNotMatch(source, /lzw_[A-Za-z0-9_-]{8,}/);
  assert.match(source, /const BASE_URL = "https:\/\/jouw-node\.voorbeeld\.ts\.net";/);
  assert.match(source, /image_url/);
  assert.doesNotMatch(source, /\bsummary\b|thumbnail/);
});

test("docs/scriptable-lezen-nos.js is het script uit de app met het adres van Lezen ingevuld", () => {
  const docs = readFileSync(new URL("../../docs/scriptable-lezen-nos.js", import.meta.url), "utf8");
  assert.equal(docs, fillWidgetScript(source, "https://lezen.bonkbox.nl"));
});
