/**
 * Nagemaakte Lezen-backend voor de telefoon- en desktopmeting (scripts/measure-mobile.mjs en
 * scripts/measure-desktop.mjs).
 * Alleen verzonnen voorbeelddata; geen echte gegevens. Start met:
 *   node scripts/mock-backend.mjs            (luistert op 127.0.0.1:8000)
 * en draai daarna `BACKEND_INTERNAL_URL=http://127.0.0.1:8000 npm start`.
 */
import { createServer } from "node:http";

const PORT = Number(process.env.MOCK_PORT || 8000);
const NOW = Date.now();
const minutes = (n) => new Date(NOW - n * 60_000).toISOString();

const SOURCES = ["NOS", "NRC", "Trouw", "de Volkskrant", "Het Parool", "RTL Nieuws", "Tweakers"];
const TITLES = [
  "Kabinet valt over asielwet na urenlang overleg in de Trêveszaal",
  "Storm legt treinverkeer in het noorden stil",
  "Inflatie daalt voor het eerst in maanden",
  "Onderzoek: jongeren lezen weer vaker een papieren boek",
  "Gemeente wil meer groen op schoolpleinen",
  "Nieuwe brug over het IJ later klaar dan gepland",
  "Ziekenhuizen kampen met lange wachtlijsten voor knieoperaties",
  "Voetbalbond kiest nieuwe bondscoach",
  "Rechter verbiedt omstreden windpark bij dorp",
  "Waterschappen waarschuwen voor hoge waterstanden",
  "Studenten protesteren tegen hogere huren",
  "Chipfabrikant opent nieuwe fabriek in Brabant",
  "Museum krijgt verloren schilderij terug",
  "Boeren en provincie bereiken akkoord over stikstof",
  "Politie zoekt getuigen van overval op juwelier",
  "Kou houdt aan: eerste nachtvorst van het seizoen",
  "Nieuwe regels voor deelscooters in grote steden",
  "Vakbonden dreigen met staking in het openbaar vervoer",
  "Wetenschappers ontdekken nieuwe soort kikker",
  "Huizenprijzen stijgen opnieuw, vooral buiten de Randstad",
  "Minister presenteert plan voor goedkopere kinderopvang",
  "Brand in loods verwoest oldtimers",
  "Schaatsseizoen begint met verrassende winnaar",
  "Gemeenteraad stemt in met autoluwe binnenstad",
  "Nieuwe app moet eenzaamheid onder ouderen tegengaan",
  "Grote drukte bij de grens door controles",
  "Bibliotheken verruimen openingstijden in de winter",
  "Onderzoek naar fraude bij subsidieregeling uitgebreid",
  "Hoogleraar: meer aandacht nodig voor lezen op de basisschool",
  "Dierentuin verwelkomt jonge olifant",
];
const SUMMARY =
  "Een verzonnen samenvatting voor de meting. Het artikel beschrijft wat er gebeurde, wie erbij betrokken is en wat de gevolgen zijn voor de komende weken.";
const REASONS = [
  ["Bovenaan bij NOS", "Op NOS Teletekst", "Groot verhaal: 5 bronnen"],
  ["Hard nieuws", "Net verschenen"],
  ["Past bij: wonen, verkeer"],
  ["Minder over voetbal"],
  [],
];

// Verhaal 3 heeft alleen een liveblog; verhaal 0 heeft naast het gewone artikel een liveblog.
const LIVEBLOG = 3;
const LIVE_TITLE = "LIVE | Storm trekt over het land, code oranje in het noorden";
const UPDATES = [
  "Code oranje verlengd tot vanavond",
  "Treinen rijden minder vaak in Groningen",
  "Boom op de weg bij Assen",
  "Veerdiensten naar de eilanden vallen uit",
  "KNMI: zwaarste windstoten verwacht rond 16.00 uur",
  "Brandweer rukt honderden keren uit",
  "Scholen sturen leerlingen eerder naar huis",
  "Schiphol schrapt vluchten",
  "Rijkswaterstaat sluit de Afsluitdijk voor vrachtverkeer",
  "Storm bereikt de kust",
  "Waarschuwing voor hoog water in de havens",
  "Weerbericht: storm trekt vanmiddag over het land",
];

function liveBlocks() {
  const blocks = [{
    type: "p",
    text: "Een verzonnen storm trekt vandaag over het land. In dit liveblog houden we je op de hoogte van de gevolgen.",
  }];
  UPDATES.forEach((title, i) => {
    blocks.push({ type: "time", text: "", at: minutes(4 + i * 17) });
    blocks.push({ type: "h", text: title });
    blocks.push({ type: "p", text: `${title}. ${SUMMARY}` });
    if (i % 3 === 0) blocks.push({ type: "p", text: "Een tweede verzonnen alinea met meer achtergrond bij deze update." });
  });
  return blocks;
}

const itemStates = new Map();
const sports = new Set([7, 22, 38, 42]);
const sportOverrides = new Map();
const sourceStates = new Map([["s-Tweakers", { always_show: true }]]);

function source(name) {
  return {
    id: `s-${name}`,
    version: 1,
    name,
    kind: "feed",
    url: "https://voorbeeld.invalid/feed",
    feed_url: "https://voorbeeld.invalid/feed",
    site_url: "",
    section: "",
    subscribed: false,
    enabled: true,
    always_show: false,
    last_error: null,
    catalog_key: null,
    article_count: 10,
    ...sourceStates.get(`s-${name}`),
  };
}

function story(index, view) {
  const source = SOURCES[index % SOURCES.length];
  const extra = index % 4 === 0 ? 4 : index % 3 === 0 ? 1 : 0;
  const sources = [source, ...SOURCES.filter((name) => name !== source).slice(0, extra)].map((name, i) => ({
    article_id: `a${index}-${i}`,
    source_id: `s-${name}`,
    name,
    url: `https://voorbeeld.invalid/${index}/${i}`,
    opens_externally: false,
    liveblog: index === LIVEBLOG && i === 0,
  }));
  if (index === 0)
    sources.push({
      article_id: "a0-live", source_id: "s-NOS", name: "NOS",
      url: "https://voorbeeld.invalid/0/live", opens_externally: false, liveblog: true,
    });
  return {
    id: `a${index}-0`,
    version: 1,
    story_key: `k${index}`,
    title: index === LIVEBLOG ? LIVE_TITLE : TITLES[index % TITLES.length],
    summary: SUMMARY,
    url: `https://voorbeeld.invalid/${index}`,
    image_url: index % 5 === 4 ? null : `/api/mock-image/${index}.svg`,
    author: "",
    section: sports.has(index) ? "Sport" : index % 2 ? "Binnenland" : "Economie",
    source_id: `s-${source}`,
    source_name: source,
    published_at: minutes(8 + index * 23),
    long_read: false,
    topics: [],
    less_topics: ["asielwet", "kabinet"],
    opened: false,
    saved: index === 54,
    read: index === 55,
    hidden: false,
    sources,
    opens_externally: false,
    liveblog: index === LIVEBLOG,
    score: 10 - index / 10,
    reasons: REASONS[index % REASONS.length],
    page_number: view === "teletext" ? 102 + index : null,
    brief:
      view === "teletext"
        ? "Het kabinet is gevallen na een lang overleg over de asielwet. De partijen konden het niet eens worden over de nareis van gezinsleden. Er komen nieuwe verkiezingen. De premier biedt vanavond het ontslag aan bij de koning."
        : null,
    ...itemStates.get(index),
  };
}

function page(view, offset, limit) {
  const all = Array.from({ length: view === "teletext" ? 15 : 60 }, (_, i) => story(i, view))
    .filter((item, index) => {
      if (view === "teletext") return true;
      if (view === "saved") return item.saved;
      if (view === "read") return item.read;
      const sport = sportOverrides.get(index) ?? sports.has(index);
      return !item.read && (view === "sport" ? sport : view !== "foryou" || !sport);
    }).slice(0, view === "foryou" ? 40 : undefined);
  return {
    items: all.slice(offset, offset + limit),
    total: all.length,
    offset,
    limit,
    has_sources: true,
    updated_at: minutes(3),
  };
}

function image(index) {
  const hue = (Number(index) * 47) % 360;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360"><rect width="640" height="360" fill="hsl(${hue} 45% 55%)"/><circle cx="460" cy="120" r="70" fill="hsl(${hue} 60% 75%)"/><rect y="250" width="640" height="110" fill="hsl(${hue} 35% 35%)"/></svg>`;
}

// Widgetcodes (alleen metadata; de nagemaakte code is verzonnen).
const widgetTokens = [];
/** Artikel-id: "a3-0" of een deep-link-id zoals 00000000-0000-4000-8000-000000000003. */
const articleIndex = (id) => (/^[0-9a-f-]{36}$/.test(id) ? Number(id.slice(-12)) : Number(id.slice(1).split("-")[0]));

// Ingelogde apparaten: dit apparaat, een iPhone via Start en een oude sessie zonder label.
const hoursAgo = (hours) => new Date(Date.now() - hours * 3600_000).toISOString();
let deviceSessions = [
  { id: "s1", device: "Chrome op Mac", method: "password", created_at: hoursAgo(30), last_seen_at: hoursAgo(0), current: true },
  { id: "s2", device: "Safari op iPhone", method: "start", created_at: hoursAgo(200), last_seen_at: hoursAgo(3), current: false },
  { id: "s3", device: null, method: null, created_at: hoursAgo(600), last_seen_at: hoursAgo(500), current: false },
];

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", "http://mock");
  const json = (body, status = 200) => {
    res.writeHead(status, { "Content-Type": "application/json" });
    res.end(JSON.stringify(body));
  };
  if (url.pathname === "/api/auth/me") return json({ id: "u1", email: "lezer@voorbeeld.nl", name: "Lezer" });
  if (url.pathname === "/api/auth/sessions") return json({ items: deviceSessions });
  if (url.pathname === "/api/auth/sessions/end-others" && req.method === "POST") {
    const ended = deviceSessions.filter((item) => !item.current).length;
    deviceSessions = deviceSessions.filter((item) => item.current);
    return json({ ended });
  }
  const deviceSession = url.pathname.match(/^\/api\/auth\/sessions\/([^/]+)$/);
  if (deviceSession && req.method === "DELETE") {
    deviceSessions = deviceSessions.filter((item) => item.id !== deviceSession[1] || item.current);
    res.writeHead(204);
    return res.end();
  }
  if (url.pathname === "/api/reading/articles/a0-0/images/cover") {
    res.writeHead(200, { "Content-Type": "image/svg+xml" });
    return res.end(image(0));
  }
  if (url.pathname.startsWith("/api/mock-image/")) {
    res.writeHead(200, { "Content-Type": "image/svg+xml" });
    return res.end(image(url.pathname.split("/").pop()?.replace(".svg", "")));
  }
  if (url.pathname === "/api/widget/tokens" && req.method === "GET") {
    return json({ tokens: widgetTokens, max_tokens: 5 });
  }
  if (url.pathname === "/api/widget/tokens" && req.method === "POST") {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const { name } = JSON.parse(Buffer.concat(chunks).toString() || "{}");
    const item = { id: `w${widgetTokens.length + 1}`, name: name || "iPhone", created_at: minutes(0), last_used_at: null };
    widgetTokens.push(item);
    return json({ token: "lzw_nagemaakte-widgetcode-voor-de-meting", item }, 201);
  }
  const widgetToken = url.pathname.match(/^\/api\/widget\/tokens\/([^/]+)$/);
  if (widgetToken && req.method === "DELETE") {
    const index = widgetTokens.findIndex((item) => item.id === widgetToken[1]);
    if (index >= 0) widgetTokens.splice(index, 1);
    res.writeHead(204);
    return res.end();
  }
  // Instellingen › Mailboxen: geen gekoppelde mailbox (geen echte adressen in de meting).
  if (url.pathname === "/api/mail/accounts" && req.method === "GET") return json({ accounts: [] });
  if (url.pathname === "/api/reading/profile") return json({
    version: 1, interests: ["Gaza"], muted: ["Voetbal"],
    learned: [{ kind: "topic", key: "less:topic:inflatie", label: "inflatie", weight: -1.5 }],
  });
  if (url.pathname === "/api/reading/sources")
    return json({
      sources: SOURCES.map(source),
      catalog: [],
      accounts: [],
      logins: { configured: false, publishers: [] },
    });
  if (url.pathname === "/api/reading/articles") {
    const view = url.searchParams.get("view") ?? "foryou";
    const offset = Number(url.searchParams.get("offset") ?? 0);
    const limit = Number(url.searchParams.get("limit") ?? 40);
    // Zoeken: de nagemaakte lijst filtert niet, maar meldt net als de server een te lange vraag.
    const words = (url.searchParams.get("q") ?? "").split(/\s+/).filter(Boolean).length;
    const note = words > 8 ? `Alleen de eerste 8 woorden tellen mee; ${words - 8} ${words === 9 ? "zoekwoord" : "zoekwoorden"} genegeerd.` : null;
    return json({ ...page(view, offset, limit), search_note: note });
  }
  const sourceChange = url.pathname.match(/^\/api\/reading\/sources\/s-(.+)$/);
  if (req.method === "PATCH" && sourceChange) {
    const name = decodeURIComponent(sourceChange[1]);
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const { version, ...changes } = JSON.parse(Buffer.concat(chunks).toString());
    const current = source(name);
    if (version !== current.version) return json({ detail: "Gewijzigd" }, 409);
    sourceStates.set(current.id, { ...sourceStates.get(current.id), ...changes, version: version + 1 });
    return json(source(name));
  }
  const sportChange = url.pathname.match(/^\/api\/reading\/articles\/a(\d+)-\d+\/sport$/);
  if (req.method === "PUT" && sportChange) {
    const index = Number(sportChange[1]);
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const { sport, expected } = JSON.parse(Buffer.concat(chunks).toString());
    const previous = sportOverrides.get(index) ?? null;
    if (expected !== undefined && expected !== previous) return json({ detail: "Gewijzigd" }, 409);
    if (sport === null) sportOverrides.delete(index);
    else sportOverrides.set(index, sport);
    return json({ previous });
  }
  if (url.pathname === "/api/reading/articles/bulk-state" && req.method === "POST") {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const { action, ids } = JSON.parse(Buffer.concat(chunks).toString());
    const changed = ids.filter((id) => {
      const index = articleIndex(id);
      const current = story(index, "latest");
      if (current.read === (action === "read")) return false;
      itemStates.set(index, { ...itemStates.get(index), read: action === "read", version: current.version + 1 });
      return true;
    });
    return json({ changed });
  }
  const state = url.pathname.match(/^\/api\/reading\/articles\/([^/]+)\/state$/);
  if (state) {
    const index = articleIndex(state[1]);
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const { action } = JSON.parse(Buffer.concat(chunks).toString());
    const changes = {
      open: { opened: true }, read: { read: true }, unread: { read: false },
      save: { saved: true }, unsave: { saved: false },
    };
    itemStates.set(index, {
      ...itemStates.get(index),
      ...changes[action],
      version: story(index, "latest").version + 1,
    });
    return json(story(index, "latest"));
  }
  const detail = url.pathname.match(/^\/api\/reading\/articles\/([^/]+)$/);
  if (detail) {
    const index = articleIndex(detail[1]);
    const cover = detail[1] === "a0-0" ? "/api/reading/articles/a0-0/images/cover" : null;
    const blocks = index === LIVEBLOG
      ? liveBlocks()
      : Array.from({ length: 18 }, () => ({ type: "p", text: SUMMARY }));
    if (cover) blocks.unshift({ type: "img", src: `${cover}?v=2`, caption: "Een verzonnen bijschrift" });
    return json({
      ...story(index, "latest"),
      image_url: cover,
      opened: true,
      body: {
        status: "ok",
        blocks,
        minutes: 2,
        reason: null,
        can_fetch: false,
        refresh: false,
        // Het liveblog laat de melding zien dat bijwerken mislukte (stand van 25 minuten terug).
        stale: index === LIVEBLOG,
        updated_at: index === LIVEBLOG ? minutes(25) : null,
      },
    });
  }
  json({ detail: "Niet gevonden" }, 404);
});

server.listen(PORT, "127.0.0.1", () => console.log(`Nagemaakte backend op http://127.0.0.1:${PORT}`));
