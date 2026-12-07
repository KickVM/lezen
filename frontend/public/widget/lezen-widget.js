// Lezen – widget voor het beginscherm (Scriptable, iOS)
//
// Toont de bovenste ongelezen verhalen uit Voor jou. Tik op een regel om het artikel in Lezen
// te openen. De widgetcode (maak je in Lezen › Instellingen › Widget op beginscherm) staat alleen
// in de iOS-sleutelhanger van dit toestel. Open dit script in Scriptable om de code te plakken,
// te vervangen of te verwijderen.
//
// Lezen is via Tailscale bereikbaar: Tailscale moet op de iPhone aan staan (bijvoorbeeld met
// "VPN on demand"). iOS bepaalt zelf wanneer de widget ververst; het script vraagt om ongeveer
// elke 15 minuten.

const BASE_URL = "https://jouw-node.voorbeeld.ts.net";

const KEY = "lezen-widget-code:" + BASE_URL;
const CACHE_FILE = "lezen-widget-cache.json";
const REFRESH_MINUTES = 15;
const COUNTS = { small: 2, medium: 4, large: 6, extraLarge: 8 };

const fm = FileManager.local();
const cachePath = fm.joinPath(fm.documentsDirectory(), CACHE_FILE);

const colors = {
  background: Color.dynamic(new Color("#ffffff"), new Color("#1c1c1e")),
  text: Color.dynamic(new Color("#1d1d1f"), new Color("#f2f2f7")),
  muted: Color.dynamic(new Color("#6e6e73"), new Color("#a1a1a6")),
  brand: Color.dynamic(new Color("#1f5fbf"), new Color("#7fb0ff")),
  warning: Color.dynamic(new Color("#a1461a"), new Color("#ffb37a")),
};

class LezenError extends Error {
  constructor(kind, message) {
    super(message);
    this.kind = kind;
  }
}

function family() {
  return config.widgetFamily || "large";
}

function itemCount() {
  if (family().startsWith("accessory")) return 1;
  return COUNTS[family()] || 4;
}

function pad(value) {
  return String(value).padStart(2, "0");
}

function clock(date) {
  return pad(date.getHours()) + ":" + pad(date.getMinutes());
}

/** "14:05" voor vandaag, "gisteren 14:05" of "3-12 14:05" daarvoor. */
function when(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const today = new Date();
  const yesterday = new Date(today.getTime() - 86400000);
  const sameDay = (a, b) => a.toDateString() === b.toDateString();
  if (sameDay(date, today)) return clock(date);
  if (sameDay(date, yesterday)) return "gisteren " + clock(date);
  return date.getDate() + "-" + (date.getMonth() + 1) + " " + clock(date);
}

function metaLine(item) {
  const parts = [item.source];
  if (item.liveblog) parts.push("Liveblog");
  parts.push(when(item.published_at));
  let line = parts.filter(Boolean).join(" · ");
  if (item.others > 0) line += " +" + item.others;
  return line;
}

function link(path) {
  return BASE_URL + (path || "/");
}

function readToken() {
  return Keychain.contains(KEY) ? Keychain.get(KEY) : "";
}

async function askToken() {
  const alert = new Alert();
  alert.title = "Widgetcode voor Lezen";
  alert.message =
    "Maak in Lezen › Instellingen › Widget op beginscherm een widgetcode en plak die hier.";
  alert.addSecureTextField("lzw_…", "");
  alert.addAction("Bewaren");
  alert.addCancelAction("Annuleren");
  if ((await alert.presentAlert()) === -1) return "";
  const token = alert.textFieldValue(0).trim();
  if (!token.startsWith("lzw_")) {
    const wrong = new Alert();
    wrong.title = "Dit is geen widgetcode";
    wrong.message = "Een widgetcode begint met lzw_. Kopieer de code opnieuw uit Lezen.";
    wrong.addAction("OK");
    await wrong.presentAlert();
    return "";
  }
  Keychain.set(KEY, token);
  return token;
}

async function load(token) {
  const request = new Request(BASE_URL + "/api/widget/voor-jou?limit=" + itemCount());
  request.headers = { Authorization: "Bearer " + token, Accept: "application/json" };
  request.timeoutInterval = 15;
  let body;
  try {
    body = await request.loadString();
  } catch {
    throw new LezenError("offline", "Geen verbinding met Lezen – staat Tailscale aan?");
  }
  const status = request.response ? request.response.statusCode : 0;
  if (status === 401) {
    throw new LezenError("token", "Widgetcode ongeldig of ingetrokken. Open het script in Scriptable.");
  }
  if (status === 429) throw new LezenError("busy", "Even te vaak ververst. Probeer het later.");
  if (status < 200 || status >= 300) {
    throw new LezenError("server", "Lezen reageert niet goed (" + status + ").");
  }
  let data;
  try {
    data = JSON.parse(body);
  } catch {
    // Een inlogpagina of foutpagina in plaats van JSON: meestal geen verbinding met de server.
    throw new LezenError("offline", "Geen verbinding met Lezen – staat Tailscale aan?");
  }
  if (!data || !Array.isArray(data.items)) throw new LezenError("server", "Onverwacht antwoord van Lezen.");
  return data.items;
}

function saveCache(items) {
  try {
    fm.writeString(cachePath, JSON.stringify({ saved_at: new Date().toISOString(), items }));
  } catch {
    // Geen cache: de widget werkt gewoon verder.
  }
}

function readCache() {
  try {
    if (!fm.fileExists(cachePath)) return null;
    const data = JSON.parse(fm.readString(cachePath));
    return data && Array.isArray(data.items) ? data : null;
  } catch {
    return null;
  }
}

function clearCache() {
  try {
    if (fm.fileExists(cachePath)) fm.remove(cachePath);
  } catch {
    // niets te doen
  }
}

function addHeader(widget, note) {
  const row = widget.addStack();
  row.centerAlignContent();
  const title = row.addText("Voor jou");
  title.font = Font.boldSystemFont(12);
  title.textColor = colors.brand;
  row.addSpacer();
  if (note) {
    const text = row.addText(note);
    text.font = Font.systemFont(10);
    text.textColor = colors.muted;
    text.lineLimit = 1;
  }
  widget.addSpacer(family() === "small" ? 4 : 6);
}

function addItems(widget, items) {
  const small = family() === "small";
  const large = family() === "large" || family() === "extraLarge";
  items.slice(0, itemCount()).forEach((item, index) => {
    if (index > 0) widget.addSpacer(small ? 6 : large ? 9 : 5);
    const row = widget.addStack();
    row.layoutVertically();
    // Kleine widgets hebben maar één tikvlak (widget.url); grotere openen het artikel per regel.
    if (!small) row.url = link(item.path);
    const title = row.addText(item.title || "");
    title.font = Font.semiboldSystemFont(small ? 13 : 14);
    title.textColor = colors.text;
    title.lineLimit = small ? 3 : large ? 2 : 1;
    title.minimumScaleFactor = 0.9;
    row.addSpacer(2);
    const meta = row.addText(metaLine(item));
    meta.font = Font.systemFont(11);
    meta.textColor = colors.muted;
    meta.lineLimit = 1;
  });
}

function message(widget, text, color) {
  const line = widget.addText(text);
  line.font = Font.systemFont(12);
  line.textColor = color || colors.muted;
}

function buildWidget(state) {
  const widget = new ListWidget();
  widget.backgroundColor = colors.background;
  widget.setPadding(12, 14, 12, 14);
  widget.refreshAfterDate = new Date(Date.now() + REFRESH_MINUTES * 60 * 1000);
  const items = state.items || [];
  widget.url = items.length && family() === "small" ? link(items[0].path) : link("/");

  if (family() === "accessoryInline") {
    widget.addText(items.length ? items[0].title : state.error || "Lezen");
    return widget;
  }
  if (family().startsWith("accessory")) {
    const text = widget.addText(items.length ? items[0].title : state.error || "Lezen");
    text.font = Font.semiboldSystemFont(13);
    text.lineLimit = 3;
    return widget;
  }

  const note = state.error && state.savedAt ? "bijgewerkt " + clock(new Date(state.savedAt)) : "";
  addHeader(widget, note);
  if (state.error && !items.length) {
    message(widget, state.error, colors.warning);
  } else if (!items.length) {
    message(widget, "Je bent bij. Geen ongelezen verhalen in Voor jou.");
  } else {
    addItems(widget, items);
    if (state.error && family() !== "small") {
      widget.addSpacer(6);
      message(widget, state.error, colors.warning);
    }
  }
  widget.addSpacer();
  return widget;
}

async function getState(token) {
  if (!token) {
    clearCache();
    return { items: [], error: "Open dit script in Scriptable en plak je widgetcode." };
  }
  try {
    const items = await load(token);
    saveCache(items);
    return { items };
  } catch (error) {
    const text = error instanceof LezenError ? error.message : "Lezen is nu niet bereikbaar.";
    if (error instanceof LezenError && error.kind === "token") {
      // Ingetrokken code: geen oude koppen meer tonen.
      clearCache();
      return { items: [], error: text };
    }
    const cached = readCache();
    return cached
      ? { items: cached.items, savedAt: cached.saved_at, error: text }
      : { items: [], error: text };
  }
}

async function menu() {
  const alert = new Alert();
  alert.title = "Lezen-widget";
  alert.message = readToken() ? "Er is een widgetcode bewaard." : "Nog geen widgetcode bewaard.";
  alert.addAction("Voorbeeld tonen");
  alert.addAction(readToken() ? "Widgetcode vervangen" : "Widgetcode plakken");
  if (readToken()) alert.addDestructiveAction("Widgetcode verwijderen");
  alert.addCancelAction("Sluiten");
  return alert.presentSheet();
}

async function main() {
  if (config.runsInWidget) {
    Script.setWidget(buildWidget(await getState(readToken())));
    return;
  }
  if (!readToken()) await askToken();
  for (;;) {
    const choice = await menu();
    if (choice === 0) {
      const widget = buildWidget(await getState(readToken()));
      await widget.presentLarge();
    } else if (choice === 1) {
      await askToken();
    } else if (choice === 2 && readToken()) {
      Keychain.remove(KEY);
      clearCache();
    } else {
      break;
    }
  }
}

await main();
Script.complete();
