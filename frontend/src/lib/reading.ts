/**
 * Lezen: types and pure helpers for the article list and the source settings.
 * Pure, so node tests can check them without a browser.
 */

export type ReadingView = "foryou" | "teletext" | "latest" | "sport" | "sources" | "saved" | "read";

export const READING_VIEWS: [ReadingView, string][] = [
  ["foryou", "Voor jou"],
  ["latest", "Nieuwste"],
  ["sport", "Sport"],
  ["sources", "Per krant"],
  ["saved", "Later lezen"],
  ["read", "Gelezen"],
  ["teletext", "Teletekst"],
];

export type StorySource = {
  article_id: string;
  source_id: string | null;
  name: string;
  url: string;
  /** Alleen te openen in de eigen app of browser van de krant (DPG Media, Financial Times). */
  opens_externally?: boolean;
  /** Een liveblog van deze krant, naast een gewoon artikel over hetzelfde verhaal. */
  liveblog?: boolean;
};

export type Story = {
  id: string;
  version: number;
  story_key: string;
  title: string;
  summary: string;
  url: string;
  image_url: string | null;
  author: string;
  section: string;
  source_id: string | null;
  source_name: string;
  published_at: string;
  long_read: boolean;
  topics: string[];
  less_topics?: string[];
  opened: boolean;
  saved: boolean;
  read: boolean;
  hidden: boolean;
  sources: StorySource[];
  /** De gekozen krant opent het artikel alleen in de eigen app of browser. */
  opens_externally?: boolean;
  /** Het hoofdartikel is een liveblog (alleen als het verhaal geen gewoon artikel heeft). */
  liveblog?: boolean;
  score: number | null;
  reasons: string[];
  /** Alleen in de Teletekst-weergave: paginanummer (102 t/m 116) en korte samenvatting. */
  page_number?: number | null;
  brief?: string | null;
};

export type StoryPage = {
  items: Story[];
  total: number;
  offset: number;
  limit: number;
  has_sources: boolean;
  updated_at: string | null;
  /** Melding als een deel van de zoekopdracht niet meetelt (meer dan 8 woorden). */
  search_note?: string | null;
};

/** Zo lang mag een zoekopdracht zijn (gelijk aan de server). */
export const SEARCH_MAX_LENGTH = 200;

export type ArticleBlock =
  | { type: "h" | "p" | "quote"; text: string }
  | { type: "list"; ordered: boolean; items: string[] }
  | { type: "img"; src: string; caption: string }
  /** Begin van een liveblogupdate: tijd als tekst ("14:32") en zo mogelijk als ISO-tijd. */
  | { type: "time"; text: string; at?: string }
  /** Hier begint de betaalmuur: alleen het openbare deel staat erboven. */
  | { type: "paywall"; text: string };

export type ReadingArticle = Story & {
  body: {
    status: string | null;
    blocks: ArticleBlock[] | null;
    minutes: number | null;
    reason: string | null;
    can_fetch: boolean;
    /** Liveblog met tekst die al even oud is: bij openen opnieuw ophalen. */
    refresh?: boolean;
    /** De tekst staat er nog, maar de laatste poging om hem bij te werken mislukte. */
    stale?: boolean;
    /** Wanneer de getoonde tekst voor het laatst wél is opgehaald (ISO), of null. */
    updated_at?: string | null;
    /** Korte naam van de uitgever, bijvoorbeeld "DPG Media". */
    publisher?: string;
  };
};

/**
 * Een kleinere kopie van een foto via de eigen afbeeldingsproxy: "thumb" voor de kleine foto in
 * de lijst, "lead" voor de brede foto van het hoofdverhaal. Andere adressen blijven gelijk.
 */
export function sizedImage(src: string, size: "thumb" | "lead"): string {
  if (!src.startsWith("/api/reading/articles/")) return src;
  return `${src}${src.includes("?") ? "&" : "?"}size=${size}`;
}

export function articleCover(src: string | null, blocks: ArticleBlock[] | null): string | null {
  if (!src || !blocks) return src;
  // Vergelijk alleen de proxyroute. De backend vergelijkt de originele afbeeldingsadressen.
  const path = src.split(/[?#]/, 1)[0];
  return blocks.some((block) => block.type === "img" && block.src.split(/[?#]/, 1)[0] === path)
    ? null : src;
}

export type NewspaperLogin = {
  publisher: string;
  name: string;
  /** Korte uitleg van de krant, bijvoorbeeld waarom automatisch inloggen niet kan. */
  note?: string;
  /** De krant blokkeert automatisch inloggen: artikelen openen in de eigen app of browser. */
  browser_only?: boolean;
  configured: boolean;
  version: number | null;
  state: "none" | "new" | "ok" | "challenge" | "failed" | "free" | "external";
  status_text: string;
  error: string | null;
};

export type ReadTarget =
  | { mode: "reader"; articleId: string; sourceName: string; viaOther: boolean }
  | { mode: "external"; url: string; sourceName: string };

/**
 * Waar een verhaal opent. Is de gekozen krant in Lezen leesbaar, dan blijft dat het doel. Opent
 * de gekozen krant alleen in de eigen app (Volkskrant, AD, FT), dan gaat Lezen via een andere
 * leesbare krant van hetzelfde verhaal (`viaOther`); is die er niet, dan is het doel de
 * directe link, zodat iOS de krantenapp kan openen.
 */
export function preferredTarget(
  story: Pick<Story, "id" | "url" | "source_name" | "opens_externally" | "sources">,
): ReadTarget {
  if (!story.opens_externally)
    return { mode: "reader", articleId: story.id, sourceName: story.source_name, viaOther: false };
  const other = story.sources.find((source) => source.opens_externally === false);
  if (other)
    return { mode: "reader", articleId: other.article_id, sourceName: other.name, viaOther: true };
  return { mode: "external", url: story.url, sourceName: story.source_name };
}

/** "Open in de Volkskrant-app": korte naam van de krant voor de knop. */
export function appLabel(name: string): string {
  const short = name
    .replace(/^de\s+/i, "")
    .replace(/\s*\(.*\)\s*$/, "")
    .trim();
  return short || name;
}

/** A story can list the same link under several feeds of one publisher. */
export function storyLinks(sources: StorySource[]) {
  const seen = new Set<string>();
  return sources.filter(({ url }) => {
    if (!url || seen.has(url)) return false;
    seen.add(url);
    return true;
  });
}

export type ReadingSource = {
  id: string;
  version: number;
  kind: "feed" | "newsletter" | "teletext";
  name: string;
  catalog_key: string | null;
  publisher?: string;
  login_publisher: string | null;
  feed_url: string;
  site_url: string;
  section: string;
  subscribed: boolean;
  enabled: boolean;
  /** "Altijd tonen in Voor jou": unread articles stay up to 7 days, right after the lead story. */
  always_show: boolean;
  mail_account_id: string | null;
  account_email: string | null;
  sender: string;
  link_domain: string;
  last_fetch_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  last_count: number;
};

export type CatalogItem = {
  key: string;
  publisher: string;
  name: string;
  feed_url: string;
  section: string;
  site_url: string;
  /** Default for "Ik heb een abonnement" (the owner's paid subscriptions). */
  subscribed: boolean;
  kind: "feed" | "teletext";
  added: boolean;
};

export type SourcesOverview = {
  sources: ReadingSource[];
  catalog: CatalogItem[];
  accounts: { id: string; email: string; provider: string; name: string }[];
  logins: { configured: boolean; publishers: NewspaperLogin[] };
};

export type Learned = {
  key: string;
  kind: "story" | "topic";
  label: string;
  weight: number;
};

export type ReadingProfile = {
  version: number | null;
  interests: string[];
  muted: string[];
  learned: Learned[];
};

export function topicPreferences(profile: ReadingProfile) {
  type Preference = { label: string; interest: boolean; more: boolean; less: boolean; muted: boolean };
  const topics = new Map<string, Preference>();
  function preference(label: string): Preference {
    const key = label.normalize("NFKD").replace(/\p{M}/gu, "").toLocaleLowerCase("nl-NL");
    const existing = topics.get(key);
    if (existing) return existing;
    const entry = { label, interest: false, more: false, less: false, muted: false };
    topics.set(key, entry);
    return entry;
  }
  for (const term of profile.interests) {
    const entry = preference(term);
    entry.interest = true;
    entry.more = true;
  }
  for (const term of profile.muted) preference(term).muted = true;
  for (const item of profile.learned) {
    if (item.kind !== "topic" || !item.weight) continue;
    const entry = preference(item.label);
    if (item.weight > 0) entry.more = true;
    else entry.less = true;
  }
  return [...topics.values()].sort((a, b) => a.label.localeCompare(b.label, "nl-NL"));
}

export type StoryAction = "open" | "save" | "unsave" | "read" | "unread" | "hide" | "unhide";

export function sportAction(view: ReadingView) {
  switch (view) {
    case "sport":
      return { sport: false, label: "Geen sport" };
    case "foryou":
    case "latest":
    case "sources":
      return { sport: true, label: "Dit is sport" };
    default:
      return null;
  }
}

/**
 * "Altijd tonen" in the "…" menu of a card: switches the source of the shown article. Only for
 * an enabled source of the owner; null otherwise (and in Teletekst, which keeps its own view).
 */
export function alwaysShowAction(
  story: Pick<Story, "source_id">,
  sources: Pick<ReadingSource, "id" | "name" | "enabled" | "always_show">[],
  view: ReadingView,
) {
  if (view === "teletext" || !story.source_id) return null;
  const source = sources.find((item) => item.id === story.source_id);
  if (!source || !source.enabled) return null;
  const on = !source.always_show;
  return {
    sourceId: source.id,
    on,
    label: on ? `Altijd tonen van ${source.name}` : `Niet meer altijd tonen van ${source.name}`,
    notice: on ? `${source.name} staat altijd in Voor jou` : `${source.name} niet meer altijd tonen`,
  };
}

export function isReadingView(value: string | undefined): value is ReadingView {
  return READING_VIEWS.some(([id]) => id === value);
}

/** "12 min geleden", "3 uur geleden", "gisteren 18:40" or "21 nov". */
export function ago(value: string, now: Date = new Date()): string {
  const at = new Date(value);
  if (Number.isNaN(at.getTime())) return "";
  const minutes = Math.round((now.getTime() - at.getTime()) / 60000);
  if (minutes < 1) return "zojuist";
  if (minutes < 60) return `${minutes} min geleden`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} uur geleden`;
  const day = (d: Date) =>
    new Intl.DateTimeFormat("nl-NL", {
      timeZone: "Europe/Amsterdam",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(d);
  const yesterday = new Date(now.getTime() - 86400000);
  if (day(at) === day(yesterday))
    return (
      "gisteren " +
      new Intl.DateTimeFormat("nl-NL", {
        timeZone: "Europe/Amsterdam",
        hour: "2-digit",
        minute: "2-digit",
      }).format(at)
    );
  return new Intl.DateTimeFormat("nl-NL", {
    timeZone: "Europe/Amsterdam",
    day: "numeric",
    month: "short",
    ...(at.getFullYear() !== now.getFullYear() ? { year: "numeric" } : {}),
  }).format(at);
}

/**
 * Korte tijd voor de metaregel van een kaart: "nu", "12 min", "14:32" (vandaag), "gisteren"
 * of "3 dec" (Europe/Amsterdam).
 */
export function shortTime(value: string, now: Date = new Date()): string {
  const at = new Date(value);
  if (Number.isNaN(at.getTime())) return "";
  const minutes = Math.round((now.getTime() - at.getTime()) / 60000);
  if (minutes < 1) return "nu";
  if (minutes < 60) return `${minutes} min`;
  const day = (d: Date) =>
    new Intl.DateTimeFormat("nl-NL", { timeZone: "Europe/Amsterdam", year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
  if (day(at) === day(now))
    return new Intl.DateTimeFormat("nl-NL", {
      timeZone: "Europe/Amsterdam",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(at);
  if (day(at) === day(new Date(now.getTime() - 86400000))) return "gisteren";
  return new Intl.DateTimeFormat("nl-NL", {
    timeZone: "Europe/Amsterdam",
    day: "numeric",
    month: "short",
    ...(at.getFullYear() !== now.getFullYear() ? { year: "numeric" } : {}),
  })
    .format(at)
    .replace(/\.$/, "");
}

/** Het aantal andere kranten met hetzelfde verhaal (dubbele namen tellen één keer). */
export function otherSourceCount(story: Pick<Story, "sources" | "source_name">): number {
  const names = new Set(story.sources.map((source) => source.name));
  names.delete(story.source_name);
  return names.size;
}

/** Is het verhaal afgezwakt met Minder hiervan? De kaart wordt dan licht gedimd, zonder label. */
export function isReduced(story: Pick<Story, "reasons">): boolean {
  return story.reasons.some((reason) => reason.startsWith("Minder "));
}

/** "NRC" or "NRC, de Volkskrant en 2 andere". */
export function sourceLine(story: Pick<Story, "sources" | "source_name">): string {
  const names = story.sources.map((s) => s.name);
  if (!names.length) return story.source_name;
  if (names.length === 1) return names[0];
  if (names.length === 2) return `${names[0]} en ${names[1]}`;
  const rest = names.length - 2;
  return `${names[0]}, ${names[1]} en ${rest} andere`;
}

/** Interests and muted topics: one per line or comma, trimmed, unique (case-insensitive). */
export function parseTerms(value: string): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const part of value.split(/[\n,;]+/)) {
    const term = part.trim().replace(/\s+/g, " ").slice(0, 60);
    const key = term.toLocaleLowerCase("nl-NL");
    if (!term || seen.has(key)) continue;
    seen.add(key);
    result.push(term);
  }
  return result.slice(0, 40);
}

/** The catalog grouped by publisher, in catalog order. */
export function catalogGroups(items: CatalogItem[]): [string, CatalogItem[]][] {
  const groups = new Map<string, CatalogItem[]>();
  for (const item of items) {
    const list = groups.get(item.publisher) ?? [];
    list.push(item);
    groups.set(item.publisher, list);
  }
  return [...groups.entries()];
}

/** The state after an action, for an immediate (optimistic) update of the list. */
export function applyAction(story: Story, action: StoryAction): Story {
  switch (action) {
    case "open":
      return { ...story, opened: true };
    case "save":
      return { ...story, saved: true };
    case "unsave":
      return { ...story, saved: false };
    case "read":
      return { ...story, read: true };
    case "unread":
      return { ...story, read: false };
    case "hide":
      return { ...story, hidden: true };
    case "unhide":
      return { ...story, hidden: false };
  }
}

/** Whether a story still belongs in a view after an action. */
export function staysInView(story: Story, view: ReadingView): boolean {
  // Teletekst houdt gelezen verhalen zichtbaar, zodat de paginanummers niet verspringen.
  if (view === "teletext") return !story.hidden;
  if (story.hidden && view !== "saved" && view !== "read") return false;
  if (view === "saved") return story.saved;
  if (view === "read") return story.read;
  // Voor jou, Nieuwste en Per krant: gelezen artikelen verhuizen naar Gelezen.
  return !story.read;
}

/** Zoveel artikelen markeert "Alles hierboven gelezen" hooguit in één keer (gelijk aan de server). */
export const ALL_READ_LIMIT = 100;

/**
 * De artikelen die "Alles hierboven gelezen" markeert: de ongelezen verhalen in de getoonde lijst,
 * één artikel per verhaal. Alleen in Nieuwste, Sport en Per krant en niet tijdens zoeken; Voor jou,
 * Later lezen, Gelezen en Teletekst hebben de knop niet.
 */
export function allReadTargets(
  items: Pick<Story, "id" | "story_key" | "read" | "hidden">[],
  view: ReadingView,
  query: string,
): string[] {
  if (query.trim() || !(view === "latest" || view === "sport" || view === "sources")) return [];
  const seen = new Set<string>();
  const ids: string[] = [];
  for (const story of items) {
    if (story.read || story.hidden || seen.has(story.story_key)) continue;
    seen.add(story.story_key);
    ids.push(story.id);
    if (ids.length === ALL_READ_LIMIT) break;
  }
  return ids;
}

/** Afstand tot de onderkant (px) waarbinnen een artikel als helemaal uitgelezen telt. */
export const END_MARGIN = 64;
/** Speling (px): zo weinig scrollruimte heeft een artikel dat al in het scherm past. */
export const SCROLL_SLACK = 24;
/** Leestijd (ms) voordat een kort artikel zonder scrollen als uitgelezen telt. */
export const SHORT_READ_MS = 1500;

/** Zo lang (ms) op de achtergrond voordat Lezen de lijst bij terugkeer stil bijwerkt. */
export const RETURN_RELOAD_MS = 10 * 60_000;

/**
 * Lijst bijwerken bij terugkeer naar de app? Alleen als Lezen lang genoeg op de achtergrond
 * stond (een iPhone houdt een beginschermapp uren in het geheugen met een oude lijst), niet bij
 * kort wisselen van app.
 */
export function reloadOnReturn(hiddenAt: number | null, now: number): boolean {
  return hiddenAt !== null && now - hiddenAt >= RETURN_RELOAD_MS;
}

export interface ScrollMetrics {
  scrollTop: number;
  clientHeight: number;
  scrollHeight: number;
}

/** Past het artikel niet in het scherm, dan moet de lezer omlaag scrollen. */
export function isScrollable(metrics: ScrollMetrics): boolean {
  return metrics.scrollHeight > metrics.clientHeight + SCROLL_SLACK;
}

/** Leesvoortgang (0-1) voor de balk onder de kop van de lezer; 0 als het artikel in beeld past. */
export function readingProgress(metrics: ScrollMetrics): number {
  if (!isScrollable(metrics)) return 0;
  const range = metrics.scrollHeight - metrics.clientHeight;
  return Math.min(1, Math.max(0, metrics.scrollTop / range));
}

/** De lezer is onderaan een scrollbaar artikel gekomen. */
export function reachedArticleEnd(metrics: ScrollMetrics): boolean {
  return (
    isScrollable(metrics) &&
    metrics.scrollTop + metrics.clientHeight >= metrics.scrollHeight - END_MARGIN
  );
}

/**
 * Of de artikeltekst zelf in de lezer staat: opgehaalde alinea's, citaten of lijsten zonder
 * ophaalfout. Alleen de intro, een foutmelding, koppen of afbeeldingen tellen niet.
 */
export function hasArticleText(blocks: ArticleBlock[] | null | undefined, problem = ""): boolean {
  if (problem || !blocks) return false;
  return blocks.some((block) => {
    if (block.type === "p" || block.type === "quote") return block.text.trim() !== "";
    return block.type === "list" && block.items.some((item) => item.trim() !== "");
  });
}

/** Of de tekst maar een deel is (het openbare stuk vóór een betaalmuur). */
export function isPartialText(blocks: ArticleBlock[] | null | undefined): boolean {
  return Boolean(blocks?.some((block) => block.type === "paywall"));
}

/**
 * Of sluiten het artikel automatisch als gelezen markeert. Een liveblog verandert nog en wordt
 * nooit automatisch gelezen; de knop Gelezen werkt wel.
 */
export function shouldAutoMarkRead(state: {
  loaded: boolean;
  textAvailable: boolean;
  read: boolean;
  reachedEnd: boolean;
  manualUnread: boolean;
  liveblog?: boolean;
}): boolean {
  return (
    state.loaded && state.textAvailable && !state.read && state.reachedEnd && !state.manualUnread &&
    !state.liveblog
  );
}

/** Het volgende verhaal uit de lijst dat in Lezen zelf opent ("Volgende" onderaan de lezer). */
export type NextStory<T = Story> = { story: T; articleId: string; sourceName: string };

/**
 * Het eerstvolgende verhaal na `currentId` in de getoonde lijst dat in de lezer opent. Verhalen die
 * alleen in de app of browser van de krant openen, en verhalen uit hetzelfde cluster, slaan we over.
 * Staat het huidige verhaal niet (meer) in de lijst, dan is er geen volgende.
 */
export function nextStory<
  T extends Pick<Story, "id" | "story_key" | "url" | "source_name" | "opens_externally" | "sources">,
>(items: T[], currentId: string | null): NextStory<T> | null {
  if (!currentId) return null;
  const index = items.findIndex((story) => story.id === currentId);
  if (index < 0) return null;
  const currentKey = items[index].story_key;
  for (const story of items.slice(index + 1)) {
    if (story.story_key === currentKey) continue;
    const target = preferredTarget(story);
    if (target.mode === "reader")
      return { story, articleId: target.articleId, sourceName: target.sourceName };
  }
  return null;
}

/** Zoveel liveblogupdates zijn direct zichtbaar; "Oudere updates tonen" toont er telkens meer. */
export const LIVE_VISIBLE = 5;
export const LIVE_STEP = 10;
/** Tekens van een liveblog zonder herkenbare updates voordat "Alles tonen" verschijnt. */
export const LIVE_PLAIN_CHARS = 1500;

export type LiveUpdate = {
  /** Tijd zoals de site hem toont ("14:32"), of leeg. */
  text: string;
  /** ISO-tijd, als de site die meegeeft. */
  at: string | null;
  title: string | null;
  /** Eerste alinea (of citaat of lijst) van de update. */
  lead: ArticleBlock | null;
  /** De rest van de update: achter "Lees verder". */
  rest: ArticleBlock[];
};

export type LiveblogLayout =
  | { kind: "updates"; intro: ArticleBlock[]; updates: LiveUpdate[] }
  | { kind: "plain"; visible: ArticleBlock[]; hidden: number };

function minutesOfDay(text: string): number | null {
  const match = /(\d{1,2})[:.](\d{2})(?!\d)/.exec(text);
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  return hours < 24 && minutes < 60 ? hours * 60 + minutes : null;
}

function blockLength(block: ArticleBlock): number {
  if (block.type === "list") return block.items.join(" ").length;
  if (block.type === "img") return 200;
  if (block.type === "paywall") return 0;
  return block.text.length;
}

/**
 * Een liveblog als intro plus updates, nieuwste eerst. Elke tijdregel (blok `time`) begint een
 * update; een kop direct erna is de titel, de eerste alinea de samenvatting. Zijn er geen twee
 * updates met tekst, dan zijn ze niet betrouwbaar te scheiden: dan de gewone tekst, ingekort tot
 * ongeveer de eerste schermen (`hidden` blokken achter "Alles tonen").
 */
export function liveblogLayout(blocks: ArticleBlock[], plainChars = LIVE_PLAIN_CHARS): LiveblogLayout {
  const intro: ArticleBlock[] = [];
  const updates: LiveUpdate[] = [];
  let current: LiveUpdate | null = null;
  for (const block of blocks) {
    if (block.type === "time") {
      current = { text: block.text.trim(), at: block.at ?? null, title: null, lead: null, rest: [] };
      updates.push(current);
    } else if (!current) {
      intro.push(block);
    } else if (block.type === "h" && !current.title && !current.lead && !current.rest.length) {
      current.title = block.text;
    } else if (!current.lead && (block.type === "p" || block.type === "quote" || block.type === "list")) {
      current.lead = block;
    } else {
      current.rest.push(block);
    }
  }
  const filled = updates.filter((update) => update.title || update.lead || update.rest.length);
  // Betrouwbaar: minstens twee updates met inhoud en hooguit een enkele lege tijdregel.
  if (filled.length >= 2 && filled.length >= updates.length * 0.8) {
    return { kind: "updates", intro, updates: newestFirst(filled) };
  }
  let used = 0;
  let count = 0;
  for (const block of blocks) {
    if (block.type === "time") {
      count += 1;
      continue;
    }
    if (used >= plainChars) break;
    used += blockLength(block);
    count += 1;
  }
  const visible = blocks.slice(0, count).filter((block) => block.type !== "time");
  const hidden = blocks.slice(count).filter((block) => block.type !== "time").length;
  return { kind: "plain", visible, hidden };
}

/** Nieuwste update eerst: op ISO-tijd als elke update die heeft, anders op de volgorde van de site. */
export function newestFirst(updates: LiveUpdate[]): LiveUpdate[] {
  const times = updates.map((update) => (update.at ? Date.parse(update.at) : Number.NaN));
  if (times.every((time) => !Number.isNaN(time))) {
    return updates
      .map((update, index) => ({ update, index, time: times[index] }))
      .sort((a, b) => b.time - a.time || a.index - b.index)
      .map(({ update }) => update);
  }
  // Alleen kloktijden: oplopend op de site (oudste bovenaan)? Dan omdraaien.
  const clock = updates.map((update) => minutesOfDay(update.text));
  const known = clock.filter((value): value is number => value !== null);
  if (known.length >= 2) {
    let rising = 0;
    let falling = 0;
    for (let i = 1; i < known.length; i += 1) {
      if (known[i] > known[i - 1]) rising += 1;
      if (known[i] < known[i - 1]) falling += 1;
    }
    if (rising > falling) return [...updates].reverse();
  }
  return updates;
}

/** Tijd van een liveblogupdate: "14:32" vandaag, anders "5 dec 14:32" (Europe/Amsterdam). */
export function liveTime(update: Pick<LiveUpdate, "text" | "at">, now: Date = new Date()): string {
  const at = update.at ? new Date(update.at) : null;
  if (!at || Number.isNaN(at.getTime())) return update.text;
  const zone = { timeZone: "Europe/Amsterdam" } as const;
  const day = (d: Date) =>
    new Intl.DateTimeFormat("nl-NL", { ...zone, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
  const clock = new Intl.DateTimeFormat("nl-NL", { ...zone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(at);
  if (day(at) === day(now)) return clock;
  const date = new Intl.DateTimeFormat("nl-NL", { ...zone, day: "numeric", month: "short" })
    .format(at)
    .replace(/\.$/, "");
  return `${date} ${clock}`;
}

/**
 * Melding boven een liveblog waarvan het bijwerken mislukte: "Bijwerken lukte niet · stand van
 * 14:32". Null als de tekst actueel is. Zonder bekende tijd alleen de eerste helft.
 */
export function staleNotice(
  body: { stale?: boolean; updated_at?: string | null } | null | undefined,
  now: Date = new Date(),
): string | null {
  if (!body?.stale) return null;
  const at = body.updated_at ? liveTime({ text: "", at: body.updated_at }, now) : "";
  return at ? `Bijwerken lukte niet · stand van ${at}` : "Bijwerken lukte niet";
}

/** Where the address of an article points to, shown as "nrc.nl". */
export function siteOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return "";
  }
}

export type FeedbackDirection = "more" | "less";

export type FeedbackChoice = { target: "topic"; topic: string } | { target: "story" };

export type FeedbackUndo = { key: string; previous: number; version: number; current?: number };

export type SourceGroup = {
  /** Publisher from the catalog; own feeds and newsletters stand alone under their name. */
  name: string;
  sources: ReadingSource[];
  enabled: number;
  /** Most recent successful fetch (ISO) across the sections, if any. */
  lastSuccessAt: string | null;
  /** Articles the last fetch brought in, summed over the enabled sections. */
  lastCount: number;
  errors: number;
  subscribed: boolean;
  /** Enabled sections with "Altijd tonen in Voor jou". */
  alwaysShown: number;
};

export type SourceSections = {
  subscribed: SourceGroup[];
  free: SourceGroup[];
  newsletters: SourceGroup[];
};

/**
 * The owner's sources grouped per newspaper/publisher and split in
 * "Met abonnement", "Gratis" and "Nieuwsbrieven uit je mail". A paper with
 * several sections becomes one group; it counts as subscribed when any
 * section is. Order follows the first appearance in `sources`.
 */
export function groupSources(sources: ReadingSource[], catalog: CatalogItem[]): SourceSections {
  const publisherOf = new Map(catalog.map((item) => [item.key, item.publisher]));
  const groups = new Map<string, SourceGroup>();
  for (const source of sources) {
    const newsletter = source.kind === "newsletter";
    const publisher = !newsletter && (
      (source.catalog_key && publisherOf.get(source.catalog_key))
      || (source.publisher !== source.name && source.publisher)
    );
    const name = publisher || source.name;
    const id = (newsletter ? "n:" : "f:") + name.toLowerCase();
    let group = groups.get(id);
    if (!group) {
      group = {
        name,
        sources: [],
        enabled: 0,
        lastSuccessAt: null,
        lastCount: 0,
        errors: 0,
        subscribed: false,
        alwaysShown: 0,
      };
      groups.set(id, group);
    }
    group.sources.push(source);
    if (source.enabled) {
      group.enabled += 1;
      group.lastCount += source.last_count || 0;
      if (source.always_show) group.alwaysShown += 1;
    }
    if (source.subscribed) group.subscribed = true;
    if (source.last_error) group.errors += 1;
    if (
      source.last_success_at &&
      (!group.lastSuccessAt || source.last_success_at > group.lastSuccessAt)
    )
      group.lastSuccessAt = source.last_success_at;
  }
  const result: SourceSections = { subscribed: [], free: [], newsletters: [] };
  for (const [id, group] of groups) {
    if (id.startsWith("n:")) result.newsletters.push(group);
    else if (group.subscribed) result.subscribed.push(group);
    else result.free.push(group);
  }
  return result;
}

export type SourceChoice = {
  /** Stabiele sleutel: "fd", "volkskrant", … of het id van een eigen feed of nieuwsbrief. */
  id: string;
  /** Korte naam voor de knop: "FD", "FTM", "Volkskrant". */
  shortName: string;
  /** Volledige naam languit: "Het Financieele Dagblad", "de Volkskrant". */
  fullName: string;
  /** De ingeschakelde bronnen (secties) van deze krant. */
  sources: ReadingSource[];
  /** Aantal bronnen met een fout bij het laatste ophalen. */
  errors: number;
};

export type SourceSection = { id: string; label: string; error: string | null };

type PublisherName = { id: string; shortName: string; fullName: string };

/** Korte en volledige namen van kranten, op de uitgeversnaam uit de catalogus. */
const PUBLISHER_NAMES: Record<string, PublisherName> = {
  "financial times": { id: "ft", shortName: "FT", fullName: "Financial Times" },
  fd: { id: "fd", shortName: "FD", fullName: "Het Financieele Dagblad" },
  "follow the money": { id: "ftm", shortName: "FTM", fullName: "Follow the Money" },
  "de volkskrant": { id: "volkskrant", shortName: "de Volkskrant", fullName: "de Volkskrant" },
  ad: { id: "ad", shortName: "AD", fullName: "Algemeen Dagblad" },
  nos: { id: "nos", shortName: "NOS", fullName: "NOS" },
  at5: { id: "at5", shortName: "AT5", fullName: "AT5" },
  "nu.nl": { id: "nu", shortName: "NU.nl", fullName: "NU.nl" },
  "rtv utrecht": { id: "rtv-utrecht", shortName: "RTV Utrecht", fullName: "RTV Utrecht" },
  "ai report": { id: "ai-report", shortName: "AI Report", fullName: "AI Report" },
};

function publisherNames(publisher: string): PublisherName {
  const known = PUBLISHER_NAMES[publisher.trim().toLocaleLowerCase("nl-NL")];
  if (known) return known;
  const id = publisher
    .toLocaleLowerCase("nl-NL")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return { id: id || publisher, shortName: publisher, fullName: publisher };
}

/**
 * De keuzeknoppen van "Per krant": de ingeschakelde bronnen samengevoegd per krant
 * (alle secties van de Volkskrant of NOS onder één knop). Eigen feeds en nieuwsbrieven
 * blijven los onder hun eigen naam. De volgorde volgt het eerste voorkomen in `sources`.
 */
export function sourceChoices(sources: ReadingSource[], catalog: CatalogItem[]): SourceChoice[] {
  const publisherOf = new Map(catalog.map((item) => [item.key, item.publisher]));
  const choices = new Map<string, SourceChoice>();
  for (const source of sources) {
    if (!source.enabled) continue;
    const publisher =
      source.kind !== "newsletter" && (
        (source.catalog_key && publisherOf.get(source.catalog_key))
        || (source.publisher !== source.name && source.publisher)
      );
    const names: PublisherName = publisher
      ? publisherNames(publisher)
      : { id: source.id, shortName: source.name, fullName: source.name };
    let choice = choices.get(names.id);
    if (!choice) {
      choice = { ...names, sources: [], errors: 0 };
      choices.set(names.id, choice);
    }
    choice.sources.push(source);
    if (source.last_error) choice.errors += 1;
  }
  // De secties staan in de volgorde van de catalogus (Voorpagina, Achtergrond, Opinie, …).
  const order = new Map(catalog.map((item, index) => [item.key, index]));
  const rank = (source: ReadingSource): number =>
    (source.catalog_key ? order.get(source.catalog_key) : undefined) ?? Number.MAX_SAFE_INTEGER;
  for (const choice of choices.values()) choice.sources.sort((a, b) => rank(a) - rank(b));
  return [...choices.values()];
}

/** De sectiefilter van een krant; leeg zolang de krant maar één bron heeft. */
export function choiceSections(choice: SourceChoice): SourceSection[] {
  if (choice.sources.length < 2) return [];
  const used = new Set<string>();
  return choice.sources.map((source) => {
    let label = source.section.trim() || (source.kind === "teletext" ? "Teletekst" : "Nieuws");
    if (used.has(label)) label = source.name;
    used.add(label);
    return { id: source.id, label, error: source.last_error };
  });
}

export type SourceSelection = {
  choice: SourceChoice;
  /** De gekozen sectie; null betekent "Alles". */
  section: SourceSection | null;
  /** De bron-id's voor `source_id` in de aanvraag. */
  ids: string[];
};

/**
 * De keuze uit het adres: `bron` is de groepssleutel (of, voor oude adressen, het id van
 * één bron), `sectie` het id van één sectie. Zonder geldige keuze geldt de eerste krant.
 */
export function resolveChoice(
  choices: SourceChoice[],
  bron: string | undefined,
  sectie?: string,
): SourceSelection | null {
  const choice =
    choices.find((item) => item.id === bron) ??
    choices.find((item) => item.sources.some((source) => source.id === bron)) ??
    choices[0];
  if (!choice) return null;
  const sections = choiceSections(choice);
  const wanted = sections.some((item) => item.id === sectie)
    ? sectie
    : sections.find((item) => item.id === bron)?.id;
  const section = sections.find((item) => item.id === wanted) ?? null;
  return { choice, section, ids: section ? [section.id] : choice.sources.map((s) => s.id) };
}

/** Het overzicht van de Teletekst-weergave heeft pagina 101; de verhalen volgen vanaf 102. */
export const TELETEXT_INDEX = 101;

/** Paginanummer van een verhaal in de Teletekst-weergave (val terug op de volgorde). */
export function teletextPage(story: Pick<Story, "page_number">, index: number): number {
  return story.page_number ?? TELETEXT_INDEX + 1 + index;
}

/** "vr 27 nov 15:42" of "za 04 jul 00:05": datum en tijd in de kopregel (Europe/Amsterdam). */
export function teletextClock(now: Date = new Date()): string {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("nl-NL", {
      timeZone: "Europe/Amsterdam",
      weekday: "short",
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    })
      .formatToParts(now)
      .map((part) => [part.type, part.value]),
  );
  const month = String(parts.month ?? "").replace(/\.$/, "");
  const weekday = String(parts.weekday ?? "").replace(/\.$/, "");
  return `${weekday} ${parts.day} ${month} ${parts.hour}:${parts.minute}`;
}

/** "3 berichten" / "1 bericht". */
export function berichten(count: number): string {
  return count === 1 ? "1 bericht" : `${count} berichten`;
}

/** Breedte van een Teletekst-scherm in tekens. */
export const TELETEXT_COLUMNS = 40;

/** De paginanummers in bladervolgorde: eerst 101, daarna de verhalen. */
export function teletextPages(items: Pick<Story, "page_number">[]): number[] {
  return [TELETEXT_INDEX, ...items.map((item, index) => teletextPage(item, index))];
}

/**
 * De volgende (+1) of vorige (-1) pagina, rondlopend zoals op Teletekst: na de laatste pagina
 * komt 101 weer, voor 101 de laatste. Een onbekende pagina begint bij 101.
 */
export function teletextStep(pages: number[], current: number, delta: 1 | -1): number {
  if (!pages.length) return TELETEXT_INDEX;
  const index = pages.indexOf(current);
  if (index < 0) return pages[0];
  return pages[(index + delta + pages.length) % pages.length];
}

/** Een getypt paginanummer (drie cijfers, 100 t/m 899), anders null. */
export function parseTeletextPage(value: string): number | null {
  const digits = value.trim();
  if (!/^[1-8][0-9]{2}$/.test(digits)) return null;
  return Number(digits);
}

/** Tekst in hooguit `width` tekens per regel, op woordgrenzen; te lange woorden worden afgebroken. */
export function wrapColumns(text: string, width: number): string[] {
  const lines: string[] = [];
  let line = "";
  for (const raw of text.replace(/\s+/g, " ").trim().split(" ")) {
    let word = raw;
    while (word.length > width) {
      if (line) {
        lines.push(line);
        line = "";
      }
      lines.push(word.slice(0, width));
      word = word.slice(width);
    }
    if (!word) continue;
    if (!line) line = word;
    else if (line.length + 1 + word.length <= width) line += ` ${word}`;
    else {
      lines.push(line);
      line = word;
    }
  }
  if (line) lines.push(line);
  return lines;
}

/**
 * Een kop op pagina 101 in het vaste raster: de titel (hooguit twee regels), stippels en het
 * paginanummer rechts uitgelijnd, bijvoorbeeld " Kabinet valt over asielwet..........104 ".
 * Elke regel is precies `columns` tekens breed.
 */
export function teletextIndexLines(title: string, page: number, columns = TELETEXT_COLUMNS): string[] {
  const number = String(page);
  // Eén spatie links, minstens twee stippels, het nummer en één spatie rechts.
  const textWidth = columns - 1 - number.length - 1;
  const lastWidth = textWidth - 2;
  let lines = wrapColumns(title, textWidth);
  if (lines.length > 2 || (lines.length === 2 && lines[1].length > lastWidth)) {
    const second = wrapColumns(lines.slice(1).join(" "), lastWidth);
    const rest = second[0] ?? "";
    lines = [lines[0], second.length > 1 ? `${rest.slice(0, lastWidth - 3).trimEnd()}...` : rest];
  } else if (lines.length === 1 && lines[0].length > lastWidth) {
    const words = wrapColumns(lines[0], lastWidth);
    lines = [words[0], words.slice(1).join(" ")];
  }
  if (!lines.length) lines = [""];
  return lines.map((line, index) => {
    if (index < lines.length - 1) return ` ${line}`.padEnd(columns, " ");
    const dots = ".".repeat(Math.max(2, textWidth - line.length));
    return ` ${line}${dots}${number} `.slice(0, columns).padEnd(columns, " ");
  });
}

const ABBREVIATIONS = new Set(["dr", "mr", "ir", "prof", "drs", "nr", "st", "bijv", "enz", "o.a", "vs"]);

/** De korte samenvatting in alinea's van hooguit twee zinnen (voelt rustiger dan één blok). */
export function briefParagraphs(brief: string | null | undefined, perParagraph = 2): string[] {
  const text = (brief ?? "").replace(/\s+/g, " ").trim();
  if (!text) return [];
  const sentences: string[] = [];
  for (const piece of text.split(/(?<=[.!?…]["'”’)]*)\s+(?=["'“‘(]?[A-Z0-9])/)) {
    const last = sentences.at(-1);
    const word = (last ?? "").split(" ").at(-1)?.replace(/[.!?…"'”’)]+$/, "").toLowerCase() ?? "";
    if (last && last.endsWith(".") && (word.length === 1 || ABBREVIATIONS.has(word))) {
      sentences[sentences.length - 1] = `${last} ${piece}`;
    } else {
      sentences.push(piece);
    }
  }
  const paragraphs: string[] = [];
  for (let i = 0; i < sentences.length; i += perParagraph)
    paragraphs.push(sentences.slice(i, i + perParagraph).join(" "));
  return paragraphs;
}

/** Hoe de lezer een artikel deelt: het deelmenu van het toestel, anders de link kopiëren. */
export type ShareMethod = "share" | "copy";

export function shareMethod(
  nav: { share?: unknown; clipboard?: { writeText?: unknown } } | undefined,
): ShareMethod | null {
  if (!nav) return null;
  if (typeof nav.share === "function") return "share";
  if (typeof nav.clipboard?.writeText === "function") return "copy";
  return null;
}

/**
 * Zet net opgehaalde tekst in het geopende artikel. Leesstatus en bewaard blijven van het open
 * artikel (die kunnen intussen zijn gewijzigd). Pas de opgehaalde tekst kan verraden dat het
 * een liveblog is (tijdblokken): die herkenning wordt overgenomen, zodat de eerste opening al
 * als liveblog toont en sluiten het niet automatisch als gelezen markeert.
 */
export function mergeFetchedBody<T extends { body: unknown; image_url?: string | null; author?: string | null; liveblog?: boolean }>(
  current: T | null,
  result: T,
): T {
  if (!current) return result;
  return {
    ...current,
    body: result.body,
    image_url: result.image_url,
    author: result.author,
    liveblog: Boolean(current.liveblog || result.liveblog),
  };
}
