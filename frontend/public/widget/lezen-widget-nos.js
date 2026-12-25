// Lezen – widget met foto's voor het beginscherm (Scriptable, iOS)
//
// Toont de twee bovenste ongelezen verhalen uit Voor jou als strakke fotokaarten: foto, kop in wit
// over een donkere verloop onderaan en "bron · tijd" eronder. Tik op een kaart om het artikel in
// Lezen te openen, tik op de kop om Lezen te openen. Heeft een artikel geen foto of laadt die niet,
// dan krijgt het een donkere kaart zonder foto.
//
// De widgetcode (maak je in Lezen › Instellingen › Widget op beginscherm) staat alleen in de
// iOS-sleutelhanger van dit toestel, onder dezelfde naam als het tekstlijst-script: heb je dat al
// ingesteld, dan hoef je de code niet opnieuw te plakken. Open dit script in Scriptable om de code
// te plakken, te vervangen of te verwijderen.
//
// Formaten: middel (twee kaarten naast elkaar) en groot (twee kaarten onder elkaar). Klein toont
// het eerste artikel; op het toegangsscherm (accessory) staat de kop van het eerste artikel. iOS
// bepaalt zelf wanneer de widget ververst; het script vraagt om ongeveer elke 15 minuten.

const BASE_URL = "https://jouw-node.voorbeeld.ts.net";

const KEY = "lezen-widget-code:" + BASE_URL;
const CACHE_FILE = "lezen-widget-nos-cache.json";
const REFRESH_MINUTES = 15;
const ITEMS = 2;
const IMAGE_PREFIX = "/api/widget/";
const JSON_TIMEOUT = 10;
const IMAGE_TIMEOUT = 8;

const fm = FileManager.local();
const cachePath = fm.joinPath(fm.documentsDirectory(), CACHE_FILE);

const colors = {
  background: Color.dynamic(new Color("#ffffff"), new Color("#111113")),
  text: Color.dynamic(new Color("#111113"), new Color("#f5f5f7")),
  muted: Color.dynamic(new Color("#6b6b70"), new Color("#9a9aa0")),
  accent: new Color("#e4002b"),
  cardTop: new Color("#34363d"),
  cardBottom: new Color("#18191d"),
  onPhoto: new Color("#ffffff"),
  onPhotoMuted: new Color("#ffffff", 0.78),
  shadow: new Color("#000000", 0.55),
  warning: Color.dynamic(new Color("#a1461a"), new Color("#ffb37a")),
};

let activeFamily = config.widgetFamily || "medium";

class LezenError extends Error {
  constructor(kind, message) {
    super(message);
    this.kind = kind;
  }
}

function family() {
  return activeFamily;
}

/** Afmetingen van de widget in punten, afgeleid van de schermbreedte (iets krapper dan iOS). */
function widgetSize() {
  const screen = Device.screenSize();
  const base = Math.min(screen.width, screen.height);
  const width = Math.round(base * 0.86);
  return {
    width,
    mediumHeight: Math.round(base * 0.4),
    largeHeight: Math.round(base * 0.89),
  };
}

function pad(value) {
  return String(value).padStart(2, "0");
}

function clock(date) {
  return pad(date.getHours()) + ":" + pad(date.getMinutes());
}

/** "nu", "14m", "3u" of "2d" sinds het tijdstip; leeg als het tijdstip onbekend is. */
function ago(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const minutes = Math.floor((Date.now() - date.getTime()) / 60000);
  if (minutes < 1) return "nu";
  if (minutes < 60) return minutes + "m";
  if (minutes < 60 * 24) return Math.floor(minutes / 60) + "u";
  return Math.floor(minutes / (60 * 24)) + "d";
}

/** "NOS · 14m", met "Liveblog" bij een liveblog en "+N" als meer uitgevers erover schrijven. */
function metaLine(item) {
  const parts = [item.source];
  if (item.liveblog) parts.push("Liveblog");
  parts.push(ago(item.published_at));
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

/** De bovenste artikelen: { id, title, source, published_at, liveblog, others, path, image_url }. */
async function load(token) {
  const request = new Request(BASE_URL + "/api/widget/voor-jou?limit=" + ITEMS);
  request.headers = { Authorization: "Bearer " + token, Accept: "application/json" };
  request.timeoutInterval = JSON_TIMEOUT;
  let body;
  try {
    body = await request.loadString();
  } catch {
    throw new LezenError("offline", "Geen verbinding met Lezen.");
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
    throw new LezenError("offline", "Geen verbinding met Lezen.");
  }
  if (!data || !Array.isArray(data.items)) throw new LezenError("server", "Onverwacht antwoord van Lezen.");
  return data.items.filter((item) => item && typeof item.title === "string").slice(0, ITEMS);
}

/** De foto van een artikel, of null als er geen is, hij te laat komt of niet te lezen is. */
async function loadPhoto(item, token) {
  const path = item.image_url;
  // Alleen een adres van de widget-API van Lezen zelf; de code gaat nooit naar een ander adres.
  if (typeof path !== "string" || !path.startsWith(IMAGE_PREFIX)) return null;
  try {
    const request = new Request(BASE_URL + path);
    request.headers = { Authorization: "Bearer " + token, Accept: "image/*" };
    request.timeoutInterval = IMAGE_TIMEOUT;
    const image = await request.loadImage();
    const status = request.response ? request.response.statusCode : 0;
    return status === 200 && image && image.size.width > 0 ? image : null;
  } catch {
    return null;
  }
}

/** Snijdt de foto bij op de kaart en legt een donker verloop onderaan voor een leesbare kop. */
function cardImage(photo, width, height) {
  const scale = 2;
  const w = Math.round(width * scale);
  const h = Math.round(height * scale);
  const context = new DrawContext();
  context.size = new Size(w, h);
  context.opaque = true;
  context.respectScreenScale = false;
  const fit = Math.max(w / photo.size.width, h / photo.size.height);
  const dw = photo.size.width * fit;
  const dh = photo.size.height * fit;
  // Iets hoger uitgelijnd dan het midden: gezichten en koppen staan meestal in de bovenhelft.
  context.drawImageInRect(photo, new Rect((w - dw) / 2, (h - dh) * 0.35, dw, dh));
  context.setFillColor(new Color("#000000", 0.1));
  context.fillRect(new Rect(0, 0, w, h));
  const start = h * 0.3;
  const steps = 48;
  const band = (h - start) / steps;
  for (let i = 0; i < steps; i++) {
    const t = (i + 1) / steps;
    context.setFillColor(new Color("#000000", 0.9 * t * t));
    context.fillRect(new Rect(0, start + i * band, w, band + 1));
  }
  return context.getImage();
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
  row.url = link("/");
  row.spacing = 6;
  const mark = row.addStack();
  mark.size = new Size(9, 9);
  mark.backgroundColor = colors.accent;
  mark.cornerRadius = 2;
  const title = row.addText("Lezen");
  title.font = Font.heavySystemFont(13);
  title.textColor = colors.text;
  row.addSpacer();
  const label = row.addText(note || "Voor jou");
  label.font = Font.mediumSystemFont(11);
  label.textColor = colors.muted;
  label.lineLimit = 1;
}

/**
 * Eén kaart: foto (of donker vlak) met kop en "bron · tijd" onderaan, aanklikbaar. Bij `whole`
 * is de kaart de hele (kleine) widget zelf in plaats van een stapel erin.
 */
function addCard(parent, item, photo, width, height, style, whole) {
  const card = whole ? parent : parent.addStack();
  if (!whole) {
    card.layoutVertically();
    card.size = new Size(width, height);
    card.cornerRadius = style.radius;
    card.url = link(item.path);
  }
  card.setPadding(style.inset, style.inset, style.inset, style.inset);
  if (photo) {
    card.backgroundImage = cardImage(photo, width, height);
  } else {
    const gradient = new LinearGradient();
    gradient.colors = [colors.cardTop, colors.cardBottom];
    gradient.locations = [0, 1];
    gradient.startPoint = new Point(0, 0);
    gradient.endPoint = new Point(1, 1);
    card.backgroundGradient = gradient;
    const bar = card.addStack();
    bar.size = new Size(26, 3);
    bar.backgroundColor = colors.accent;
    bar.cornerRadius = 1.5;
  }
  card.addSpacer();

  const titleRow = card.addStack();
  const title = titleRow.addText(item.title || "");
  title.font = Font.boldSystemFont(style.title);
  title.textColor = colors.onPhoto;
  title.lineLimit = 3;
  title.minimumScaleFactor = 0.85;
  title.shadowColor = colors.shadow;
  title.shadowRadius = 2;
  title.shadowOffset = new Point(0, 1);
  titleRow.addSpacer();

  card.addSpacer(style.gap);
  const metaRow = card.addStack();
  const meta = metaRow.addText(metaLine(item));
  meta.font = Font.mediumSystemFont(style.meta);
  meta.textColor = colors.onPhotoMuted;
  meta.lineLimit = 1;
  meta.shadowColor = colors.shadow;
  meta.shadowRadius = 2;
  meta.shadowOffset = new Point(0, 1);
  metaRow.addSpacer();
  return card;
}

function message(widget, text, color) {
  const line = widget.addText(text);
  line.font = Font.systemFont(12);
  line.textColor = color || colors.muted;
}

function buildWidget(state) {
  const widget = new ListWidget();
  widget.backgroundColor = colors.background;
  widget.refreshAfterDate = new Date(Date.now() + REFRESH_MINUTES * 60 * 1000);
  const items = state.items || [];
  const photos = state.photos || [];
  const size = widgetSize();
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

  if (family() === "small") {
    if (items.length) {
      const side = Math.round(size.mediumHeight * 1.05);
      addCard(widget, items[0], photos[0], side, side, {
        inset: 12, title: 14, meta: 10.5, gap: 4,
      }, true);
    } else {
      widget.setPadding(12, 12, 12, 12);
      addHeader(widget, "");
      widget.addSpacer(6);
      message(widget, state.error || "Geen ongelezen verhalen.", state.error ? colors.warning : colors.muted);
    }
    return widget;
  }

  const large = family() !== "medium";
  const edge = 12;
  const gap = 8;
  widget.setPadding(edge, edge, edge, edge);
  const note = state.error && state.savedAt ? "bijgewerkt " + clock(new Date(state.savedAt)) : "";
  addHeader(widget, note);
  widget.addSpacer(8);

  if (!items.length) {
    message(
      widget,
      state.error || "Je bent bij. Geen ongelezen verhalen in Voor jou.",
      state.error ? colors.warning : colors.muted,
    );
    widget.addSpacer();
    return widget;
  }

  const headerHeight = 16 + 8;
  const inner = size.width - 2 * edge;
  if (large) {
    const height = Math.floor((size.largeHeight - 2 * edge - headerHeight - gap) / 2);
    items.slice(0, ITEMS).forEach((item, index) => {
      if (index > 0) widget.addSpacer(gap);
      addCard(widget, item, photos[index], inner, height, {
        radius: 16, inset: 14, title: 18, meta: 12, gap: 5,
      });
    });
  } else {
    const height = size.mediumHeight - 2 * edge - headerHeight;
    const width = Math.floor((inner - gap) / 2);
    const row = widget.addStack();
    row.spacing = gap;
    items.slice(0, ITEMS).forEach((item, index) => {
      addCard(row, item, photos[index], width, height, {
        radius: 14, inset: 10, title: 12.5, meta: 10, gap: 3,
      });
    });
  }
  if (state.error) {
    widget.addSpacer(4);
    message(widget, state.error, colors.warning);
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
    const photos = await Promise.all(items.map((item) => loadPhoto(item, token)));
    return { items, photos };
  } catch (error) {
    const text = error instanceof LezenError ? error.message : "Lezen is nu niet bereikbaar.";
    if (error instanceof LezenError && error.kind === "token") {
      // Ingetrokken code: geen oude koppen meer tonen.
      clearCache();
      return { items: [], error: text };
    }
    const cached = readCache();
    return cached
      ? { items: cached.items.slice(0, ITEMS), photos: [], savedAt: cached.saved_at, error: text }
      : { items: [], error: text };
  }
}

async function menu() {
  const alert = new Alert();
  alert.title = "Lezen-widget met foto's";
  alert.message = readToken() ? "Er is een widgetcode bewaard." : "Nog geen widgetcode bewaard.";
  alert.addAction("Voorbeeld middel");
  alert.addAction("Voorbeeld groot");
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
    if (choice === 0 || choice === 1) {
      activeFamily = choice === 0 ? "medium" : "large";
      const widget = buildWidget(await getState(readToken()));
      await (choice === 0 ? widget.presentMedium() : widget.presentLarge());
    } else if (choice === 2) {
      await askToken();
    } else if (choice === 3 && readToken()) {
      Keychain.remove(KEY);
      clearCache();
    } else {
      break;
    }
  }
}

main().then(
  () => Script.complete(),
  () => Script.complete(),
);
