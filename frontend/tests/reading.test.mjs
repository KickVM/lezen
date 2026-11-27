import test from "node:test";
import assert from "node:assert/strict";
import {
  READING_VIEWS,
  TELETEXT_INDEX,
  ago,
  applyAction,
  berichten,
  briefParagraphs,
  catalogGroups,
  groupSources,
  isReadingView,
  parseTerms,
  siteOf,
  sourceLine,
  staysInView,
  storyLinks,
  teletextClock,
  teletextNeighbours,
  teletextPage,
} from "../src/lib/reading.ts";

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

test("views: six tabs with Voor jou first and Teletekst right after it", () => {
  assert.deepEqual(
    READING_VIEWS.map(([, label]) => label),
    ["Voor jou", "Teletekst", "Nieuwste", "Per krant", "Later lezen", "Gelezen"],
  );
  assert.ok(isReadingView("saved"));
  assert.ok(isReadingView("teletext"));
  assert.ok(!isReadingView("onbekend"));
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
  assert.equal(staysInView(read, "latest"), true);
  assert.equal(staysInView(read, "read"), true);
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
  assert.match(teletextClock(new Date("2026-07-03T22:05:00Z")), /^za 4 jul 00:05$/);
});

test("browsing from page to page stops at the first and last story", () => {
  const items = [{ id: "a" }, { id: "b" }, { id: "c" }];
  assert.deepEqual(teletextNeighbours(items, "a"), { previous: null, next: items[1] });
  assert.deepEqual(teletextNeighbours(items, "b"), { previous: items[0], next: items[2] });
  assert.deepEqual(teletextNeighbours(items, "c"), { previous: items[1], next: null });
  assert.deepEqual(teletextNeighbours(items, "x"), { previous: null, next: null });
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
  const src = (id, name, extra = {}) => ({ id, version: 1, kind: "feed", name, catalog_key: null, feed_url: "", site_url: "", section: "", subscribed: false, enabled: true, mail_account_id: null, account_email: null, sender: "", link_domain: "", last_fetch_at: null, last_success_at: null, last_error: null, last_count: 0, ...extra });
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
});
