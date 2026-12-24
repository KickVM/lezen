import test from "node:test";
import assert from "node:assert/strict";
import {
  READING_VIEWS,
  alwaysShowAction,
  allReadTargets,
  ALL_READ_LIMIT,
  staleNotice,
  sizedImage,
  isPartialText,
  TELETEXT_INDEX,
  ago,
  applyAction,
  berichten,
  briefParagraphs,
  catalogGroups,
  groupSources,
  isReadingView,
  parseTerms,
  topicPreferences,
  preferredTarget,
  nextStory,
  appLabel,
  articleCover,
  choiceSections,
  resolveChoice,
  sourceChoices,
  siteOf,
  sourceLine,
  sportAction,
  staysInView,
  isScrollable,
  reachedArticleEnd,
  readingProgress,
  shouldAutoMarkRead,
  RETURN_RELOAD_MS,
  reloadOnReturn,
  shareMethod,
  LIVE_VISIBLE,
  liveblogLayout,
  liveTime,
  newestFirst,
  hasArticleText,
  storyLinks,
  teletextClock,
  teletextIndexLines,
  teletextPages,
  teletextStep,
  parseTeletextPage,
  wrapColumns,
  shortTime,
  otherSourceCount,
  isReduced,
  TELETEXT_COLUMNS,
  teletextPage,
} from "../src/lib/reading.ts";

test("de lezer toont een proxyafbeelding met bijschrift slechts eenmaal", () => {
  const root = "/api/reading/articles/a1/images";
  const cover = `${root}/cover`;
  const figure = { type: "img", src: `${cover}?v=2#foto`, caption: "Foto bij het artikel" };
  assert.equal(articleCover(cover, [figure]), null);
  assert.equal(articleCover(cover, [{ ...figure, src: `${root}/0` }]), cover);
  assert.equal(articleCover(cover, null), cover);
  assert.equal(articleCover(null, [figure]), null);
});

const story = {
  id: "a1",
  version: 1,
  story_key: "k",
  title: "Voorbeeldtitel",
  summary: "",
  url: "https://www.voorbeeldkrant.nl/a/1",
  image_url: null,
  author: "",
  section: "Economie",
  source_id: "s1",
  source_name: "Voorbeeldkrant",
  published_at: "2026-11-23T08:00:00Z",
  long_read: false,
  topics: ["economie"],
  opened: false,
  saved: false,
  read: false,
  hidden: false,
  sources: [],
  score: 1,
  reasons: [],
};

test("zeven weergaven met Voor jou vooraan en Sport na Nieuwste", () => {
  assert.deepEqual(
    READING_VIEWS.map(([, label]) => label),
    ["Voor jou", "Nieuwste", "Sport", "Per krant", "Later lezen", "Gelezen", "Teletekst"],
  );
  assert.ok(isReadingView("saved"));
  assert.ok(isReadingView("teletext"));
  assert.ok(!isReadingView("onbekend"));
});

test("sportcorrecties staan alleen in de vier nieuwslijsten", () => {
  for (const view of ["foryou", "latest", "sources"]) {
    assert.deepEqual(sportAction(view), { sport: true, label: "Dit is sport" });
  }
  assert.deepEqual(sportAction("sport"), { sport: false, label: "Geen sport" });
  for (const view of ["saved", "read", "teletext"]) {
    assert.equal(sportAction(view), null);
  }
});

test("times read naturally in Dutch", () => {
  const now = new Date("2026-11-23T12:00:00Z");
  assert.equal(ago("2026-11-23T11:59:40Z", now), "zojuist");
  assert.equal(ago("2026-11-23T11:48:00Z", now), "12 min geleden");
  assert.equal(ago("2026-11-23T09:00:00Z", now), "3 uur geleden");
  assert.equal(ago("2026-11-22T08:15:00Z", now), "gisteren 09:15");
  assert.equal(ago("2026-11-19T08:15:00Z", now), "19 nov");
  assert.equal(ago("geen datum", now), "");
});

test("source line names up to two sources", () => {
  const names = (list) => list.map((name) => ({ article_id: "", source_id: null, name, url: "" }));
  assert.equal(sourceLine({ ...story, sources: [] }), "Voorbeeldkrant");
  assert.equal(sourceLine({ ...story, sources: names(["A", "B"]) }), "A en B");
  assert.equal(sourceLine({ ...story, sources: names(["A", "B", "C", "D"]) }), "A, B en 2 andere");
});

test("newspaper choices keep the default first and show each available URL once", () => {
  const lead = { article_id: "a1", source_id: "s1", name: "Voorbeeldkrant", url: story.url };
  const alias = { ...lead, name: "Voorbeeldkrant Economie" };
  const alternative = { article_id: "a2", source_id: "s2", name: "Andere krant", url: "https://example.com/2" };
  assert.deepEqual(storyLinks([lead, alias, alternative, { ...lead, url: "" }]), [lead, alternative]);
});

test("interests are trimmed, unique and capped", () => {
  assert.deepEqual(parseTerms(" AI\nklimaat, Klimaat ;  economie  van morgen\n\n"), [
    "AI",
    "klimaat",
    "economie van morgen",
  ]);
  assert.equal(parseTerms(Array.from({ length: 50 }, (_, i) => `t${i}`).join("\n")).length, 40);
});

test("actions update a story and decide whether it stays in a view", () => {
  const read = applyAction(story, "read");
  assert.equal(read.read, true);
  assert.equal(staysInView(read, "foryou"), false);
  assert.equal(staysInView(read, "latest"), false);
  assert.equal(staysInView(read, "sources"), false);
  assert.equal(staysInView(read, "sport"), false);
  assert.equal(staysInView(read, "read"), true);
  assert.equal(staysInView(story, "latest"), true);
  assert.equal(staysInView(story, "sources"), true);
  const saved = applyAction(story, "save");
  assert.equal(staysInView(saved, "saved"), true);
  assert.equal(staysInView(applyAction(saved, "unsave"), "saved"), false);
  assert.equal(staysInView(applyAction(story, "hide"), "latest"), false);
  assert.equal(staysInView(applyAction(saved, "hide"), "saved"), true);
});

test("Teletekst keeps read stories (stable page numbers) but drops hidden ones", () => {
  assert.equal(staysInView(applyAction(story, "read"), "teletext"), true);
  assert.equal(staysInView(applyAction(story, "save"), "teletext"), true);
  assert.equal(staysInView(applyAction(story, "hide"), "teletext"), false);
});

test("Teletekst page numbers follow the server and start at 102", () => {
  assert.equal(TELETEXT_INDEX, 101);
  assert.equal(teletextPage({ page_number: 107 }, 0), 107);
  assert.equal(teletextPage({}, 0), 102);
  assert.equal(teletextPage({ page_number: null }, 14), 116);
  assert.equal(berichten(1), "1 bericht");
  assert.equal(berichten(12), "12 berichten");
});

test("the Teletekst header shows Dutch date and time in Amsterdam", () => {
  assert.match(teletextClock(new Date("2026-11-27T14:42:00Z")), /^vr 27 nov 15:42$/);
  assert.match(teletextClock(new Date("2026-07-03T22:05:00Z")), /^za 04 jul 00:05$/);
});

test("bladeren op Teletekst loopt rond: na de laatste pagina komt 101 weer", () => {
  const pages = teletextPages([{ page_number: 102 }, { page_number: null }, { page_number: 104 }]);
  assert.deepEqual(pages, [101, 102, 103, 104]);
  assert.equal(teletextStep(pages, 101, 1), 102);
  assert.equal(teletextStep(pages, 104, 1), 101);
  assert.equal(teletextStep(pages, 101, -1), 104);
  assert.equal(teletextStep(pages, 103, -1), 102);
  assert.equal(teletextStep(pages, 150, 1), 101);
  assert.equal(teletextStep([], 101, 1), 101);
});

test("een getypt paginanummer heeft drie cijfers tussen 100 en 899", () => {
  assert.equal(parseTeletextPage("104"), 104);
  assert.equal(parseTeletextPage(" 101 "), 101);
  assert.equal(parseTeletextPage("10"), null);
  assert.equal(parseTeletextPage("999"), null);
  assert.equal(parseTeletextPage("0a1"), null);
});

test("koppen op 101 passen precies in 40 kolommen met stippels en het nummer rechts", () => {
  assert.equal(TELETEXT_COLUMNS, 40);
  const [line] = teletextIndexLines("Kabinet valt over asielwet", 104);
  assert.equal(line, " Kabinet valt over asielwet.........104 ");
  assert.equal(line.length, 40);
  const long = teletextIndexLines(
    "Ziekenhuizen kampen met lange wachtlijsten voor knieoperaties en heupoperaties in het hele land",
    107,
  );
  assert.equal(long.length, 2);
  for (const l of long) assert.equal(l.length, 40);
  assert.match(long[1], /\.\.\.\.*107 $/);
  assert.ok(long[0].startsWith(" Ziekenhuizen kampen met lange"));
  // Een titel die net niet op één regel past, krijgt een tweede regel met de stippels.
  const near = teletextIndexLines("Storm legt het treinverkeer in noorden stil", 102);
  for (const l of near) assert.equal(l.length, 40);
  assert.match(near.at(-1), /\.{2,}102 $/);
});

test("tekst breekt op woordgrenzen en lange woorden worden afgebroken", () => {
  assert.deepEqual(wrapColumns("een twee drie", 8), ["een twee", "drie"]);
  assert.deepEqual(wrapColumns("abcdefghij", 4), ["abcd", "efgh", "ij"]);
  assert.deepEqual(wrapColumns("  ", 4), []);
});

test("de metaregel van een kaart toont een korte tijd", () => {
  const now = new Date("2026-12-05T13:32:00Z");
  assert.equal(shortTime("2026-12-05T13:31:50Z", now), "nu");
  assert.equal(shortTime("2026-12-05T13:20:00Z", now), "12 min");
  assert.equal(shortTime("2026-12-05T09:05:00Z", now), "10:05");
  assert.equal(shortTime("2026-12-04T09:05:00Z", now), "gisteren");
  assert.equal(shortTime("2026-12-01T09:05:00Z", now), "1 dec");
  assert.equal(shortTime("geen datum", now), "");
});

test("andere bronnen tellen per naam en afgezwakte verhalen herken je aan Minder", () => {
  const sources = (...names) => names.map((name, i) => ({ article_id: String(i), source_id: null, name, url: "" }));
  assert.equal(otherSourceCount({ source_name: "NOS", sources: sources("NOS") }), 0);
  assert.equal(otherSourceCount({ source_name: "NOS", sources: sources("NOS", "NRC", "NRC", "Trouw") }), 2);
  assert.equal(isReduced({ reasons: ["Minder over voetbal"] }), true);
  assert.equal(isReduced({ reasons: ["Hard nieuws"] }), false);
});

test("a brief splits into short paragraphs without breaking abbreviations", () => {
  assert.deepEqual(briefParagraphs(""), []);
  assert.deepEqual(briefParagraphs(null), []);
  assert.deepEqual(briefParagraphs("Een. Twee. Drie. Vier. Vijf."), ["Een. Twee.", "Drie. Vier.", "Vijf."]);
  assert.deepEqual(briefParagraphs("Een. Twee. Drie. Vier.", 4), ["Een. Twee. Drie. Vier."]);
  assert.deepEqual(
    briefParagraphs("Minister J. Jansen sprak met dr. De Vries over het plan. Daarna volgde een debat. Klaar."),
    ["Minister J. Jansen sprak met dr. De Vries over het plan. Daarna volgde een debat.", "Klaar."],
  );
});

test("catalog groups keep the publisher order", () => {
  const item = (key, publisher) => ({ key, publisher, name: key, feed_url: "", section: "", site_url: "", subscribed: false, kind: "feed", added: false });
  const groups = catalogGroups([item("a", "NRC"), item("b", "NOS"), item("c", "NRC")]);
  assert.deepEqual(groups.map(([p, items]) => [p, items.map((i) => i.key)]), [
    ["NRC", ["a", "c"]],
    ["NOS", ["b"]],
  ]);
  assert.equal(siteOf("https://www.voorbeeldkrant.nl/x"), "voorbeeldkrant.nl");
  assert.equal(siteOf("geen adres"), "");
});

test("sources group per publisher and split in subscription, free and newsletters", () => {
  const cat = (key, publisher) => ({ key, publisher, name: key, feed_url: "", section: "", site_url: "", subscribed: false, kind: "feed", added: true });
  const src = (id, name, extra = {}) => ({ id, version: 1, kind: "feed", name, catalog_key: null, feed_url: "", site_url: "", section: "", subscribed: false, enabled: true, always_show: false, mail_account_id: null, account_email: null, sender: "", link_domain: "", last_fetch_at: null, last_success_at: null, last_error: null, last_count: 0, ...extra });
  const catalog = [cat("vk-a", "Voorbeeldkrant"), cat("vk-b", "Voorbeeldkrant"), cat("nws", "Nieuwsdienst")];
  const out = groupSources(
    [
      src("1", "Voorbeeldkrant Opinie", { catalog_key: "vk-a", subscribed: true, last_count: 4, last_success_at: "2026-11-23T08:00:00Z" }),
      src("2", "Nieuwsdienst", { catalog_key: "nws" }),
      src("3", "Voorbeeldkrant Economie", { catalog_key: "vk-b", enabled: false, last_count: 9, last_error: "Fout", last_success_at: "2026-11-24T08:00:00Z" }),
      src("4", "Eigen blog"),
      src("5", "Ochtendbrief", { kind: "newsletter", subscribed: true }),
    ],
    catalog,
  );
  assert.deepEqual(out.subscribed.map((g) => g.name), ["Voorbeeldkrant"]);
  assert.deepEqual(out.free.map((g) => g.name), ["Nieuwsdienst", "Eigen blog"]);
  assert.deepEqual(out.newsletters.map((g) => g.name), ["Ochtendbrief"]);
  const vk = out.subscribed[0];
  assert.equal(vk.sources.length, 2);
  assert.equal(vk.enabled, 1);
  assert.equal(vk.lastCount, 4);
  assert.equal(vk.errors, 1);
  assert.equal(vk.lastSuccessAt, "2026-11-24T08:00:00Z");
  assert.equal(vk.alwaysShown, 0);
});

test("always shown sections count per group, only when enabled", () => {
  const cat = (key, publisher) => ({ key, publisher, name: key, feed_url: "", section: "", site_url: "", subscribed: false, kind: "feed", added: true });
  const src = (id, name, extra = {}) => ({ id, version: 1, kind: "feed", name, catalog_key: null, feed_url: "", site_url: "", section: "", subscribed: false, enabled: true, always_show: false, mail_account_id: null, account_email: null, sender: "", link_domain: "", last_fetch_at: null, last_success_at: null, last_error: null, last_count: 0, ...extra });
  const out = groupSources(
    [
      src("1", "Voorbeeldkrant Opinie", { catalog_key: "vk-a", always_show: true }),
      src("2", "Voorbeeldkrant Economie", { catalog_key: "vk-b", always_show: true, enabled: false }),
      src("3", "Voorbeeldbrief", { kind: "newsletter", always_show: true }),
    ],
    [cat("vk-a", "Voorbeeldkrant"), cat("vk-b", "Voorbeeldkrant")],
  );
  assert.equal(out.free[0].alwaysShown, 1);
  assert.equal(out.newsletters[0].alwaysShown, 1);
});

test("the card menu switches always showing the source of the shown article", () => {
  const sources = [
    { id: "s1", name: "Voorbeeldbrief", enabled: true, always_show: false },
    { id: "s2", name: "Dagblad Noord", enabled: true, always_show: true },
    { id: "s3", name: "Dagblad Uit", enabled: false, always_show: false },
  ];
  assert.deepEqual(alwaysShowAction({ source_id: "s1" }, sources, "foryou"), {
    sourceId: "s1",
    on: true,
    label: "Altijd tonen van Voorbeeldbrief",
    notice: "Voorbeeldbrief staat altijd in Voor jou",
  });
  const off = alwaysShowAction({ source_id: "s2" }, sources, "latest");
  assert.equal(off.on, false);
  assert.equal(off.label, "Niet meer altijd tonen van Dagblad Noord");
  assert.equal(alwaysShowAction({ source_id: "s3" }, sources, "foryou"), null);
  assert.equal(alwaysShowAction({ source_id: "onbekend" }, sources, "foryou"), null);
  assert.equal(alwaysShowAction({ source_id: null }, sources, "foryou"), null);
  assert.equal(alwaysShowAction({ source_id: "s1" }, sources, "teletext"), null);
});

// ---------- Per krant: korte knoppen, secties samengevoegd ----------

const pick = (key, publisher, name, section = "", kind = "feed") => ({
  key, publisher, name, feed_url: "", section, site_url: "", subscribed: false, kind, added: true,
});
const own = (id, name, catalogKey = null, extra = {}) => ({
  id, version: 1, kind: "feed", name, catalog_key: catalogKey, login_publisher: null, feed_url: "",
  site_url: "", section: "", subscribed: false, enabled: true, mail_account_id: null,
  account_email: null, sender: "", link_domain: "", last_fetch_at: null, last_success_at: null,
  last_error: null, last_count: 0, ...extra,
});
const paperCatalog = [
  pick("ft", "Financial Times", "Financial Times"),
  pick("fd", "FD", "Het Financieele Dagblad"),
  pick("ftm", "Follow the Money", "Follow the Money", "Onderzoek"),
  pick("volkskrant", "de Volkskrant", "de Volkskrant", "Voorpagina"),
  pick("volkskrant-achtergrond", "de Volkskrant", "de Volkskrant Nieuws & achtergrond", "Achtergrond"),
  pick("volkskrant-opinie", "de Volkskrant", "de Volkskrant Opinie", "Opinie"),
  pick("volkskrant-economie", "de Volkskrant", "de Volkskrant Economie", "Economie"),
  pick("ad", "AD", "AD", "Voorpagina"),
  pick("nos", "NOS", "NOS Nieuws"),
  pick("nos-binnenland", "NOS", "NOS Binnenland", "Binnenland"),
  pick("nos-teletekst", "NOS", "NOS Teletekst", "Teletekst", "teletext"),
  pick("rtv-utrecht", "RTV Utrecht", "RTV Utrecht", "Utrecht"),
  pick("nu", "NU.nl", "NU.nl"),
  pick("ai-report", "AI Report", "AI Report", "AI"),
];
const paperSources = [
  own("s-ft", "Financial Times", "ft"),
  own("s-fd", "Het Financieele Dagblad", "fd"),
  own("s-ftm", "Follow the Money", "ftm", { section: "Onderzoek" }),
  own("s-vk", "de Volkskrant", "volkskrant", { section: "Voorpagina" }),
  own("s-vk-a", "de Volkskrant Nieuws & achtergrond", "volkskrant-achtergrond", { section: "Achtergrond" }),
  own("s-vk-o", "de Volkskrant Opinie", "volkskrant-opinie", { section: "Opinie" }),
  own("s-vk-e", "de Volkskrant Economie", "volkskrant-economie", { section: "Economie", enabled: false }),
  own("s-ad", "AD", "ad", { section: "Voorpagina" }),
  own("s-nos", "NOS Nieuws", "nos"),
  own("s-nos-b", "NOS Binnenland", "nos-binnenland", { section: "Binnenland" }),
  own("s-nos-t", "NOS Teletekst", "nos-teletekst", { section: "Teletekst", kind: "teletext" }),
  own("s-rtv", "RTV Utrecht", "rtv-utrecht", { section: "Utrecht" }),
  own("s-nu", "NU.nl", "nu"),
  own("s-ai", "AI Report", "ai-report", { section: "AI" }),
];

test("per krant: korte namen op de knoppen, volledige naam languit", () => {
  const choices = sourceChoices(paperSources, paperCatalog);
  assert.deepEqual(
    choices.map((c) => [c.id, c.shortName]),
    [
      ["ft", "FT"], ["fd", "FD"], ["ftm", "FTM"], ["volkskrant", "de Volkskrant"], ["ad", "AD"],
      ["nos", "NOS"], ["rtv-utrecht", "RTV Utrecht"], ["nu", "NU.nl"], ["ai-report", "AI Report"],
    ],
  );
  const full = Object.fromEntries(choices.map((c) => [c.shortName, c.fullName]));
  assert.equal(full.FD, "Het Financieele Dagblad");
  assert.equal(full.FT, "Financial Times");
  assert.equal(full.FTM, "Follow the Money");
  assert.equal(full["de Volkskrant"], "de Volkskrant");
  assert.equal(full.AD, "Algemeen Dagblad");
  assert.equal(full.NOS, "NOS");
  assert.equal(full["RTV Utrecht"], "RTV Utrecht");
});

test("per krant: alle ingeschakelde secties vallen onder één knop", () => {
  const choices = sourceChoices(paperSources, paperCatalog);
  const volkskrant = choices.find((c) => c.id === "volkskrant");
  assert.deepEqual(volkskrant.sources.map((s) => s.id), ["s-vk", "s-vk-a", "s-vk-o"]); // Economie staat uit
  assert.deepEqual(choiceSections(volkskrant).map((s) => s.label), ["Voorpagina", "Achtergrond", "Opinie"]);
  const nos = choices.find((c) => c.id === "nos");
  assert.deepEqual(choiceSections(nos).map((s) => s.label), ["Nieuws", "Binnenland", "Teletekst"]);
  assert.deepEqual(choiceSections(choices.find((c) => c.id === "fd")), []);
  assert.equal(choices.filter((c) => c.shortName === "NOS").length, 1);
});

test("per krant: eigen feeds en nieuwsbrieven blijven los, fouten tellen mee", () => {
  const sources = [
    own("f1", "Eigen blog"),
    own("n1", "Wekelijkse brief", null, { kind: "newsletter" }),
    own("n2", "Wekelijkse brief", "ad", { kind: "newsletter" }),
    own("s-fd", "FD", "fd", { last_error: "timeout" }),
    own("s-x", "Uitgeschakeld", null, { enabled: false }),
  ];
  const choices = sourceChoices(sources, paperCatalog);
  assert.deepEqual(choices.map((c) => [c.id, c.shortName, c.fullName]), [
    ["f1", "Eigen blog", "Eigen blog"],
    ["n1", "Wekelijkse brief", "Wekelijkse brief"],
    ["n2", "Wekelijkse brief", "Wekelijkse brief"],
    ["fd", "FD", "Het Financieele Dagblad"],
  ]);
  assert.equal(choices[3].errors, 1);
  assert.equal(choices[0].errors, 0);
  assert.deepEqual(sourceChoices([], paperCatalog), []);
});

test("per krant: de keuze uit het adres, ook voor oude bron-adressen", () => {
  const choices = sourceChoices(paperSources, paperCatalog);
  assert.deepEqual(resolveChoice(choices, "volkskrant").ids, ["s-vk", "s-vk-a", "s-vk-o"]);
  assert.equal(resolveChoice(choices, "volkskrant").section, null);
  const section = resolveChoice(choices, "volkskrant", "s-vk-o");
  assert.deepEqual(section.ids, ["s-vk-o"]);
  assert.equal(section.section.label, "Opinie");
  // Oud adres met één bron-id: de krant en die sectie.
  const legacy = resolveChoice(choices, "s-nos-b");
  assert.equal(legacy.choice.id, "nos");
  assert.deepEqual(legacy.ids, ["s-nos-b"]);
  assert.deepEqual(resolveChoice(choices, "s-fd").ids, ["s-fd"]);
  // Een sectie van een andere krant telt niet; onbekend of leeg geeft de eerste krant.
  assert.equal(resolveChoice(choices, "fd", "s-vk-o").choice.id, "fd");
  assert.equal(resolveChoice(choices, "volkskrant", "s-nos").section, null);
  assert.equal(resolveChoice(choices, "onbekend").choice.id, "ft");
  assert.equal(resolveChoice(choices, undefined).choice.id, "ft");
  assert.equal(resolveChoice([], "fd"), null);
});

const nosSource = { article_id: "n1", source_id: "s-nos", name: "NOS", url: "https://nos.nl/a", opens_externally: false };
const vkSource = {
  article_id: "v1",
  source_id: "s-vk",
  name: "de Volkskrant",
  url: "https://www.volkskrant.nl/a",
  opens_externally: true,
};

test("preferredTarget: een leesbare lead blijft het leesdoel", () => {
  const target = preferredTarget({
    ...story,
    id: "n1",
    source_name: "NOS",
    opens_externally: false,
    sources: [nosSource, vkSource],
  });
  assert.deepEqual(target, { mode: "reader", articleId: "n1", sourceName: "NOS", viaOther: false });
  // Oudere antwoorden zonder vlag gelden als leesbaar.
  assert.equal(preferredTarget({ ...story, sources: [] }).mode, "reader");
});

test("preferredTarget: een externe lead gaat via een andere leesbare krant", () => {
  const target = preferredTarget({
    ...story,
    id: "v1",
    source_name: "de Volkskrant",
    url: vkSource.url,
    opens_externally: true,
    sources: [vkSource, nosSource],
  });
  assert.deepEqual(target, { mode: "reader", articleId: "n1", sourceName: "NOS", viaOther: true });
});

test("preferredTarget: zonder leesbare krant opent de directe link in de eigen app", () => {
  const target = preferredTarget({
    ...story,
    id: "v1",
    source_name: "de Volkskrant",
    url: vkSource.url,
    opens_externally: true,
    sources: [vkSource, { ...vkSource, article_id: "f1", name: "FT", url: "https://www.ft.com/a" }],
  });
  assert.deepEqual(target, { mode: "external", url: vkSource.url, sourceName: "de Volkskrant" });
});

test("nextStory: het eerstvolgende verhaal dat in Lezen opent", () => {
  const a = { ...story, id: "a", story_key: "k-a", opens_externally: false, sources: [] };
  const sameCluster = { ...story, id: "a2", story_key: "k-a", opens_externally: false, sources: [] };
  const external = {
    ...story, id: "v1", story_key: "k-v", source_name: "de Volkskrant", url: vkSource.url,
    opens_externally: true, sources: [vkSource],
  };
  const viaOther = {
    ...story, id: "v2", story_key: "k-w", source_name: "de Volkskrant", url: vkSource.url,
    opens_externally: true, sources: [vkSource, nosSource],
  };
  const b = { ...story, id: "b", story_key: "k-b", source_name: "NOS", opens_externally: false, sources: [] };
  const items = [a, sameCluster, external, viaOther, b];
  // Zelfde cluster en alleen-extern slaan we over; een andere leesbare krant telt wel.
  assert.deepEqual(nextStory(items, "a"), { story: viaOther, articleId: "n1", sourceName: "NOS" });
  assert.deepEqual(nextStory(items, "v2"), { story: b, articleId: "b", sourceName: "NOS" });
  // Aan het eind van de lijst, onbekend of zonder huidig verhaal: geen volgende.
  assert.equal(nextStory(items, "b"), null);
  assert.equal(nextStory(items, "onbekend"), null);
  assert.equal(nextStory(items, null), null);
  assert.equal(nextStory([a, external], "a"), null);
});

test("appLabel: korte naam van de krant voor de knop", () => {
  assert.equal(appLabel("de Volkskrant"), "Volkskrant");
  assert.equal(appLabel("AD"), "AD");
  assert.equal(appLabel("Financial Times (feed)"), "Financial Times");
  assert.equal(appLabel("de"), "de");
});

test("a read story leaves the feeds but stays in saved, read and Teletekst", () => {
  const savedRead = applyAction(applyAction(story, "save"), "read");
  for (const view of ["foryou", "latest", "sources"]) {
    assert.equal(staysInView(savedRead, view), false);
  }
  assert.equal(staysInView(savedRead, "saved"), true);
  assert.equal(staysInView(savedRead, "read"), true);
  assert.equal(staysInView(savedRead, "teletext"), true);
});

test("the end of an article is reached only when scrolled to the bottom", () => {
  const long = { scrollTop: 0, clientHeight: 800, scrollHeight: 3000 };
  assert.equal(isScrollable(long), true);
  assert.equal(reachedArticleEnd(long), false);
  assert.equal(reachedArticleEnd({ ...long, scrollTop: 1500 }), false);
  assert.equal(reachedArticleEnd({ ...long, scrollTop: 2140 }), true);
  assert.equal(reachedArticleEnd({ ...long, scrollTop: 2200 }), true);
  // Een kort artikel telt hier niet: dat gaat via de korte leestijd.
  const short = { scrollTop: 0, clientHeight: 800, scrollHeight: 810 };
  assert.equal(isScrollable(short), false);
  assert.equal(reachedArticleEnd(short), false);
});

test("closing marks an article as read only after reading to the end", () => {
  const base = {
    loaded: true,
    textAvailable: true,
    read: false,
    reachedEnd: true,
    manualUnread: false,
  };
  assert.equal(shouldAutoMarkRead(base), true);
  assert.equal(shouldAutoMarkRead({ ...base, reachedEnd: false }), false);
  assert.equal(shouldAutoMarkRead({ ...base, read: true }), false);
  assert.equal(shouldAutoMarkRead({ ...base, manualUnread: true }), false);
  assert.equal(shouldAutoMarkRead({ ...base, loaded: false }), false);
});

test("zonder getoonde artikeltekst markeert sluiten niets als gelezen", () => {
  const closed = (blocks, problem) =>
    shouldAutoMarkRead({
      loaded: true,
      textAvailable: hasArticleText(blocks, problem),
      read: false,
      reachedEnd: true,
      manualUnread: false,
    });
  const short = [{ type: "p", text: "Een kort bericht." }];
  // Kort artikel met tekst: wel gelezen.
  assert.equal(closed(short), true);
  assert.equal(closed([{ type: "list", ordered: false, items: ["Eerste punt"] }]), true);
  // Ophaalfout: geen blocks (alleen intro en reden) of een foutmelding in de lezer.
  assert.equal(closed(null), false);
  assert.equal(closed(short, "Ophalen is mislukt."), false);
  // Lege body, of alleen een kop en afbeelding.
  assert.equal(closed([]), false);
  assert.equal(closed([{ type: "p", text: "   " }]), false);
  assert.equal(
    closed([
      { type: "h", text: "Tussenkop" },
      { type: "img", src: "/foto", caption: "Foto" },
    ]),
    false,
  );
});

test("onderwerpvoorkeuren combineren interesses en duimen op één regel", () => {
  const result = topicPreferences({
    version: 1,
    interests: ["Israël"],
    muted: ["Klimaat"],
    learned: [
      { key: "topic:israel", kind: "topic", label: "israel", weight: 1.5 },
      { key: "less:topic:israel", kind: "topic", label: "israel", weight: -1.5 },
      { key: "less:story:x", kind: "story", label: "Een verhaal", weight: -1.5 },
    ],
  });
  assert.deepEqual(result, [
    { label: "Israël", interest: true, more: true, less: true, muted: false },
    { label: "Klimaat", interest: false, more: false, less: false, muted: true },
  ]);
});

// ---------- Liveblogs ----------

const p = (text) => ({ type: "p", text });
const h = (text) => ({ type: "h", text });
const time = (text, at) => (at ? { type: "time", text, at } : { type: "time", text });

test("liveblogLayout splitst intro en updates en zet de nieuwste update bovenaan", () => {
  const layout = liveblogLayout([
    p("De storm trekt vandaag over het land."),
    time("", "2026-12-06T13:20:00Z"),
    h("Bomen omgewaaid"),
    p("In het oosten zijn bomen omgewaaid."),
    { type: "img", src: "/api/reading/articles/x/images/3", caption: "" },
    p("Tweede alinea van deze update."),
    time("", "2026-12-06T14:10:00Z"),
    h("Code oranje"),
    p("Het KNMI geeft code oranje af."),
  ]);
  assert.equal(layout.kind, "updates");
  assert.deepEqual(layout.intro, [p("De storm trekt vandaag over het land.")]);
  assert.deepEqual(layout.updates.map((u) => u.title), ["Code oranje", "Bomen omgewaaid"]);
  const older = layout.updates[1];
  assert.deepEqual(older.lead, p("In het oosten zijn bomen omgewaaid."));
  assert.equal(older.rest.length, 2);
  assert.equal(layout.updates[0].rest.length, 0);
});

test("liveblogLayout draait kloktijden om als de site de oudste update bovenaan zet", () => {
  const oldestFirst = [
    time("09:05"), p("Eerste melding."),
    time("10:15"), p("Tweede melding."),
    time("11:30"), p("Derde melding."),
  ];
  const layout = liveblogLayout(oldestFirst);
  assert.equal(layout.kind, "updates");
  assert.deepEqual(layout.updates.map((u) => u.text), ["11:30", "10:15", "09:05"]);
  // Al nieuwste eerst: de volgorde blijft.
  const newest = liveblogLayout([time("11:30"), p("C."), time("10:15"), p("B."), time("09:05"), p("A.")]);
  assert.deepEqual(newest.updates.map((u) => u.text), ["11:30", "10:15", "09:05"]);
  // Zonder tijden: de volgorde van de site.
  const plain = newestFirst([{ text: "", at: null }, { text: "gisteren", at: null }]);
  assert.deepEqual(plain.map((u) => u.text), ["", "gisteren"]);
});

test("liveblogLayout valt terug op een ingekorte gewone tekst als updates niet te scheiden zijn", () => {
  const blocks = Array.from({ length: 12 }, (_, i) => p(`Alinea ${i} `.padEnd(300, "x")));
  const layout = liveblogLayout(blocks);
  assert.equal(layout.kind, "plain");
  assert.equal(layout.visible.length, 5);
  assert.equal(layout.hidden, 7);
  // Eén tijdregel is geen betrouwbare scheiding; de tijdregel zelf verdwijnt uit de tekst.
  const one = liveblogLayout([p("Intro."), time("14:32"), p("Enige update.")]);
  assert.equal(one.kind, "plain");
  assert.deepEqual(one.visible, [p("Intro."), p("Enige update.")]);
  assert.equal(one.hidden, 0);
});

test("liveblogLayout slaat een enkele lege tijdregel over en houdt vijf updates zichtbaar", () => {
  const blocks = [];
  for (let i = 0; i < 9; i += 1) blocks.push(time(`1${i}:00`), p(`Update ${i}.`));
  blocks.push(time("19:30"));
  const layout = liveblogLayout(blocks);
  assert.equal(layout.kind, "updates");
  assert.equal(layout.updates.length, 9);
  assert.equal(layout.updates[0].text, "18:00");
  assert.equal(LIVE_VISIBLE, 5);
});

test("liveTime toont de kloktijd vandaag en de datum op een andere dag (Europe/Amsterdam)", () => {
  const now = new Date("2026-12-06T15:00:00Z");
  assert.equal(liveTime({ text: "", at: "2026-12-06T13:32:00Z" }, now), "14:32");
  assert.match(liveTime({ text: "", at: "2026-12-05T20:05:00Z" }, now), /^5 dec 21:05$/);
  assert.equal(liveTime({ text: "14:32", at: null }, now), "14:32");
  assert.equal(liveTime({ text: "vandaag 9:05", at: "geen tijd" }, now), "vandaag 9:05");
});

test("een liveblog wordt bij sluiten nooit automatisch als gelezen gemarkeerd", () => {
  const base = { loaded: true, textAvailable: true, read: false, reachedEnd: true, manualUnread: false };
  assert.equal(shouldAutoMarkRead({ ...base, liveblog: true }), false);
  assert.equal(shouldAutoMarkRead({ ...base, liveblog: false }), true);
});

test("reloadOnReturn werkt de lijst alleen bij na lang genoeg op de achtergrond", () => {
  const now = 1_000_000_000;
  assert.equal(reloadOnReturn(null, now), false);
  assert.equal(reloadOnReturn(now - 60_000, now), false);
  assert.equal(reloadOnReturn(now - RETURN_RELOAD_MS + 1, now), false);
  assert.equal(reloadOnReturn(now - RETURN_RELOAD_MS, now), true);
  assert.equal(reloadOnReturn(now - 3 * 60 * 60_000, now), true);
});

test("shareMethod kiest het deelmenu, anders kopiëren, anders niets", () => {
  const share = () => undefined;
  const writeText = () => undefined;
  assert.equal(shareMethod({ share, clipboard: { writeText } }), "share");
  assert.equal(shareMethod({ clipboard: { writeText } }), "copy");
  assert.equal(shareMethod({ share: "nee" }), null);
  assert.equal(shareMethod({}), null);
  assert.equal(shareMethod(undefined), null);
});

test("readingProgress: verhouding van het scrollen, 0 als alles in beeld past", () => {
  assert.equal(readingProgress({ scrollTop: 0, clientHeight: 800, scrollHeight: 2800 }), 0);
  assert.equal(readingProgress({ scrollTop: 1000, clientHeight: 800, scrollHeight: 2800 }), 0.5);
  assert.equal(readingProgress({ scrollTop: 2000, clientHeight: 800, scrollHeight: 2800 }), 1);
  // iOS laat even voorbij het eind veren; de balk blijft binnen 0-1.
  assert.equal(readingProgress({ scrollTop: 2100, clientHeight: 800, scrollHeight: 2800 }), 1);
  assert.equal(readingProgress({ scrollTop: -40, clientHeight: 800, scrollHeight: 2800 }), 0);
  assert.equal(readingProgress({ scrollTop: 0, clientHeight: 800, scrollHeight: 805 }), 0);
});

test("allReadTargets: ongelezen verhalen uit Nieuwste, Sport en Per krant, één artikel per verhaal", () => {
  const items = [
    { id: "a", story_key: "k1", read: false, hidden: false },
    { id: "b", story_key: "k1", read: false, hidden: false },
    { id: "c", story_key: "k2", read: true, hidden: false },
    { id: "d", story_key: "k3", read: false, hidden: true },
    { id: "e", story_key: "k4", read: false, hidden: false },
  ];
  for (const view of ["latest", "sport", "sources"]) assert.deepEqual(allReadTargets(items, view, ""), ["a", "e"]);
  // Niet in Voor jou, Later lezen, Gelezen of Teletekst, en niet tijdens zoeken.
  for (const view of ["foryou", "saved", "read", "teletext"]) assert.deepEqual(allReadTargets(items, view, ""), []);
  assert.deepEqual(allReadTargets(items, "latest", "storm"), []);
  assert.deepEqual(allReadTargets(items, "latest", "  "), ["a", "e"]);
  // Hooguit evenveel als de server in één keer aanneemt.
  const many = Array.from({ length: 150 }, (_, i) => ({ id: `x${i}`, story_key: `s${i}`, read: false, hidden: false }));
  assert.equal(allReadTargets(many, "latest", "").length, ALL_READ_LIMIT);
  assert.equal(ALL_READ_LIMIT, 100);
});

test("staleNotice: melding met de stand van de tekst, alleen als bijwerken mislukte", () => {
  const now = new Date("2026-12-06T15:00:00+01:00");
  assert.equal(staleNotice({ stale: false, updated_at: "2026-12-06T14:32:00+01:00" }, now), null);
  assert.equal(staleNotice(undefined, now), null);
  assert.equal(
    staleNotice({ stale: true, updated_at: "2026-12-06T14:32:00+01:00" }, now),
    "Bijwerken lukte niet · stand van 14:32",
  );
  assert.equal(
    staleNotice({ stale: true, updated_at: "2026-12-05T22:10:00+01:00" }, now),
    "Bijwerken lukte niet · stand van 5 dec 22:10",
  );
  assert.equal(staleNotice({ stale: true, updated_at: null }, now), "Bijwerken lukte niet");
});

test("sizedImage vraagt bij de eigen proxy een kleinere kopie, andere adressen blijven", () => {
  assert.equal(
    sizedImage("/api/reading/articles/a1/images/cover?v=abc", "thumb"),
    "/api/reading/articles/a1/images/cover?v=abc&size=thumb",
  );
  assert.equal(sizedImage("/api/reading/articles/a1/images/cover", "lead"), "/api/reading/articles/a1/images/cover?size=lead");
  assert.equal(sizedImage("https://cdn.voorbeeld.nl/foto.jpg", "thumb"), "https://cdn.voorbeeld.nl/foto.jpg");
});

test("isPartialText: tekst met betaalmuur is niet uitgelezen", () => {
  assert.equal(isPartialText([{ type: "p", text: "Openbaar deel." }, { type: "paywall", text: "" }]), true);
  assert.equal(isPartialText([{ type: "p", text: "Hele tekst." }]), false);
  assert.equal(isPartialText(null), false);
});
