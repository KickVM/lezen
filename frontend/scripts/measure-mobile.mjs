/**
 * Telefoonmeting in Playwright WebKit met het profiel "iPhone 13" (390 × 844).
 * Meet per leesweergave de horizontale overloop en het aantal kaarten in de eerste viewport,
 * de positie van de ondernavigatie tijdens het scrollen en de Teletekst-weergave op 390 px.
 *
 * Vereist een draaiende `next start` met de nagemaakte backend (scripts/mock-backend.mjs).
 * Draai in Docker, zonder root-bestanden in de worktree (zie docs/LEZEN.md):
 *   docker run --rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp \
 *     -v "$PWD/scripts:/scripts:ro" -v /tmp/lezen-meting:/out \
 *     mcr.microsoft.com/playwright:v1.49.1-jammy sh -c \
 *     'mkdir -p /tmp/pw && cd /tmp/pw && npm i -s playwright@1.49.1 >/dev/null && \
 *      cp /scripts/measure-mobile.mjs . && node measure-mobile.mjs'
 * Uitvoer: JSON op stdout en schermafbeeldingen in $OUT (standaard /out). Exitcode 1 bij een fout.
 */
import assert from "node:assert/strict";
import { devices, webkit } from "playwright";

const BASE = process.env.BASE_URL || "http://127.0.0.1:3000";
const OUT = process.env.OUT || "/out";
const VIEWS = ["foryou", "latest", "sport", "sources", "saved", "read"];

const browser = await webkit.launch();
const context = await browser.newContext({
  ...devices["iPhone 13"], locale: "nl-NL", timezoneId: "Europe/Amsterdam", serviceWorkers: "block",
});
await context.addCookies([{ name: "lezen_session", value: "meting", url: BASE }]);
const mobilePage = await context.newPage();
let page = mobilePage;
page.setDefaultTimeout(10_000);
const result = { viewport: page.viewportSize(), views: {}, nav: [], teletext: {} };
const failures = [];

async function open(path, ready) {
  await page.goto(`${BASE}${path}`, { waitUntil: "networkidle" });
  try {
    await page.waitForSelector(ready, { timeout: 15_000 });
  } catch (error) {
    throw new Error(`${page.url()}: ${(await page.locator("body").innerText()).slice(0, 350)}`, { cause: error });
  }
  await page.evaluate(() => document.fonts.ready);
  // De lijst onthoudt de scrollpositie per sessie; meet altijd vanaf de bovenkant.
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(100);
}

/** Kaarten tussen de onderrand van de kop en de bovenrand van de ondernavigatie. */
function countCards() {
  return page.evaluate(() => {
    const header = document.querySelector(".app-header")?.getBoundingClientRect().bottom ?? 0;
    const nav = document.querySelector(".mobile-nav")?.getBoundingClientRect().top ?? innerHeight;
    const cards = [...document.querySelectorAll(".reading-list > li")].map((li) => li.getBoundingClientRect());
    // Het "…"-menu: het zichtbare knopje is klein, het aanraakvlak (::before) moet 44 × 44 px zijn.
    const more = document.querySelector(".story-more");
    let moreTarget = null;
    if (more) {
      const r = more.getBoundingClientRect();
      const before = getComputedStyle(more, "::before");
      const grow = (v) => -parseFloat(v) || 0;
      moreTarget = {
        width: Math.round(r.width + grow(before.left) + grow(before.right)),
        height: Math.round(r.height + grow(before.top) + grow(before.bottom)),
      };
    }
    return {
      viewportHeight: innerHeight,
      overflowX: document.documentElement.scrollWidth - innerWidth,
      visible: cards.filter((r) => r.bottom > header && r.top < nav).length,
      fullyVisible: cards.filter((r) => r.top >= header && r.bottom <= nav).length,
      firstCardTop: Math.round(cards[0]?.top ?? 0),
      cardHeights: cards.slice(0, 6).map((r) => Math.round(r.height)),
      reasonLabels: document.querySelectorAll(".reading-list .reading-reasons, .reading-list [class*='reason']").length,
      // Na het laden is de lijst niet meer "bezig" (aria-busy bleef soms hangen bij een snel antwoord).
      busy: document.querySelector(".reading-list")?.getAttribute("aria-busy") === "true",
      moreTarget,
    };
  });
}

for (const view of VIEWS) {
  await open(view === "foryou" ? "/" : `/?tab=${view}`, ".reading-list > li");
  const metrics = await countCards();
  result.views[view] = metrics;
  await page.screenshot({ path: `${OUT}/${view}.png` });
  if (metrics.overflowX > 0) failures.push(`${view}: horizontale overloop van ${metrics.overflowX}px`);
  if (metrics.busy) failures.push(`${view}: lijst blijft aria-busy na het laden`);
}

// Volledig scherm (beginschermapp zonder Safari-balken): 390 × 844.
result.fullScreen = {};
await page.setViewportSize({ width: 390, height: 844 });
for (const view of ["foryou", "latest"]) {
  await open(view === "foryou" ? "/" : `/?tab=${view}`, ".reading-list > li");
  const { visible, fullyVisible, overflowX } = await countCards();
  result.fullScreen[view] = { visible, fullyVisible, overflowX };
}
await page.setViewportSize(result.viewport);

// Alle zes labels en hitvlakken op de iPhone 13 in de beginschermapp.
await page.setViewportSize({ width: 390, height: 844 });
await open("/?tab=sport", ".reading-list > li");
result.navTargets = await page.locator(".mobile-nav a").evaluateAll((links) => links.map((link) => {
  const label = link.querySelector("span");
  const rect = link.getBoundingClientRect();
  return {
    label: label.textContent, width: rect.width, height: rect.height,
    clipped: label.scrollWidth > label.clientWidth,
    current: link.getAttribute("aria-current") === "page",
  };
}));
assert.deepEqual(result.navTargets.map(({ label }) => label),
  ["Voor jou", "Nieuwste", "Sport", "Per krant", "Later lezen", "Teletekst"]);
assert.ok(result.navTargets.every(({ width, height, clipped }) => width >= 44 && height >= 44 && !clipped));
assert.equal(result.navTargets.find(({ current }) => current)?.label, "Sport");
await page.getByRole("button", { name: "Meer opties" }).click();
await page.locator(".more-menu-panel").getByRole("link", { name: "Gelezen", exact: true }).click();
await page.waitForURL("**/?tab=read");
await open("/?tab=saved", ".reading-list > li");
assert.equal(await page.getByRole("link", { name: "Naar Gelezen" }).getAttribute("href"), "/?tab=read");
await page.setViewportSize(result.viewport);

// Ondernavigatie: blijft onderaan bij elke scrollpositie (ook helemaal onderaan).
await open("/?tab=latest", ".reading-list > li");
const max = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
for (const fraction of [0, 0.25, 0.5, 0.75, 1]) {
  await page.evaluate((y) => window.scrollTo(0, y), Math.round(max * fraction));
  await page.waitForTimeout(150);
  const position = await page.evaluate(() => {
    const nav = document.querySelector(".mobile-nav");
    const rect = nav?.getBoundingClientRect();
    return {
      scrollY: Math.round(scrollY),
      navBottom: rect ? Math.round(rect.bottom) : null,
      navHeight: rect ? Math.round(rect.height) : null,
      innerHeight,
      parent: nav?.parentElement?.tagName ?? null,
    };
  });
  result.nav.push(position);
  if (position.navBottom !== position.innerHeight)
    failures.push(`ondernavigatie: bottom ${position.navBottom} ≠ ${position.innerHeight} bij scrollY ${position.scrollY}`);
}
await page.screenshot({ path: `${OUT}/nav-onderaan.png` });

// Teletekst op 390 px: past binnen de breedte, 40 kolommen, zwarte achtergrond, grote aanraakdoelen.
await open("/?tab=teletext", ".tt");
async function teletextMetrics() {
  return page.evaluate(() => {
    const screen = document.querySelector(".tt-screen") ?? document.querySelector(".tt");
    const rect = screen?.getBoundingClientRect();
    const style = screen ? getComputedStyle(screen) : null;
    const probe = document.createElement("span");
    probe.textContent = "0".repeat(40);
    probe.style.whiteSpace = "pre";
    probe.style.font = "inherit";
    screen?.appendChild(probe);
    const fortyWidth = probe.getBoundingClientRect().width;
    probe.remove();
    const targets = [...document.querySelectorAll(".tt button, .tt a, .tt input")]
      .filter((el) => el.getClientRects().length)
      .map((el) => el.getBoundingClientRect())
      .filter((r) => r.height < 44 || r.width < 44).length;
    return {
      overflowX: document.documentElement.scrollWidth - innerWidth,
      screenLeft: Math.round(rect?.left ?? 0),
      screenWidth: Math.round(rect?.width ?? 0),
      background: style?.backgroundColor ?? null,
      fontFamily: style?.fontFamily ?? null,
      fontSize: style?.fontSize ?? null,
      fortyColumnsWidth: Math.round(fortyWidth * 10) / 10,
      rows: document.querySelectorAll(".tt-index-row, .tt-row").length,
      fastext: [...document.querySelectorAll(".tt-fastext button")].map((b) => b.textContent?.trim()),
      smallTargets: targets,
    };
  });
}
result.teletext.index = await teletextMetrics();
await page.screenshot({ path: `${OUT}/teletext-101.png` });
const pageInput = page.locator(".tt-page-input");
if (await pageInput.count()) {
  await pageInput.fill("104");
  await pageInput.press("Enter");
  await page.waitForTimeout(200);
  result.teletext.jump = await page.evaluate(() => document.querySelector(".tt-page-input")?.value ?? null);
  result.teletext.article = await teletextMetrics();
  await page.screenshot({ path: `${OUT}/teletext-104.png` });
  await page.keyboard.press("ArrowRight");
  await page.waitForTimeout(150);
  result.teletext.afterArrowRight = await page.evaluate(() => document.querySelector(".tt-page-input")?.value ?? null);
}
for (const [name, value] of Object.entries(result.teletext)) {
  if (value && typeof value === "object" && value.overflowX > 0) failures.push(`teletekst ${name}: overloop ${value.overflowX}px`);
}

// Licht thema: de Teletekst-achtergrond blijft zwart.
await page.emulateMedia({ colorScheme: "light" });
await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
result.teletext.lightBackground = await page.evaluate(() => {
  const screen = document.querySelector(".tt-screen") ?? document.querySelector(".tt");
  return screen ? getComputedStyle(screen).backgroundColor : null;
});

await page.setViewportSize({ width: 390, height: 844 });
const sportEndpoint = "**/api/reading/articles/*/sport";
let releaseSport;
await page.route(sportEndpoint, async (route) => {
  if (route.request().postDataJSON().expected === undefined) {
    await new Promise((resolve) => { releaseSport = resolve; });
  }
  await route.continue();
});
result.sport = {};
for (const [view, label] of [["foryou", "Dit is sport"], ["sport", "Geen sport"]]) {
  await open(`/?tab=${view}`, ".reading-list > li");
  const list = page.locator(".reading-list");
  const firstStory = list.locator(".story-link").first();
  const storyHeading = await firstStory.evaluate((link) => link.closest("h3").id);
  const card = list.locator(`#${storyHeading} .story-link`);
  if (view === "foryou") await list.locator(".story-more").first().click();
  else await firstStory.click();
  const action = page.getByRole("dialog").getByRole("button", { name: label, exact: true });
  const target = await action.boundingBox();
  assert.ok(target.width >= 44 && target.height >= 44);
  const request = page.waitForRequest((req) => req.url().endsWith("/sport") && req.method() === "PUT");
  await action.click();
  await request;
  await card.waitFor({ state: "hidden" });
  await page.getByRole("dialog").waitFor({ state: "hidden" });
  assert.ok(releaseSport, "De kaart verdwijnt terwijl de API-aanroep nog wacht");
  releaseSport();
  releaseSport = undefined;
  const notice = page.locator('.reading-notice-slot[data-compact="true"]');
  await notice.getByRole("button", { name: "Ongedaan maken" }).click();
  await card.waitFor();
  result.sport[view] = { target: [target.width, target.height], restored: true };
}
await page.unroute(sportEndpoint);

// "Altijd tonen": het "…"-menu (aanzetten en Ongedaan maken) en de schakelaar in Instellingen.
await open("/?tab=foryou", ".reading-list > li");
await page.locator(".reading-list .story-more").first().click();
const alwaysAction = page.getByRole("dialog").getByRole("button", { name: /^Altijd tonen van / });
const alwaysTarget = await alwaysAction.boundingBox();
assert.ok(alwaysTarget.width >= 44 && alwaysTarget.height >= 44);
const isSourcePatch = (req) => req.url().includes("/api/reading/sources/") && req.method() === "PATCH";
let sourcePatch = page.waitForRequest(isSourcePatch);
await alwaysAction.click();
assert.equal((await sourcePatch).postDataJSON().always_show, true);
sourcePatch = page.waitForRequest(isSourcePatch);
await page.locator('.reading-notice-slot[data-compact="true"]')
  .getByRole("button", { name: "Ongedaan maken" }).click();
assert.equal((await sourcePatch).postDataJSON().always_show, false);
await open("/instellingen", "#reading-interests");
await page.locator(".reading-group-toggle").first().click();
const alwaysSwitch = page.getByRole("switch", { name: "Altijd tonen in Voor jou" }).first();
const switchLabel = await page.locator(".reading-always").first().boundingBox();
result.alwaysShow = {
  menu: [alwaysTarget.width, alwaysTarget.height],
  settings: [Math.round(switchLabel.width), Math.round(switchLabel.height)],
  overflow: await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
};
assert.ok(await alwaysSwitch.isVisible());
if (switchLabel.height < 44) failures.push(`Altijd tonen: aanraakvlak ${switchLabel.height}px hoog`);
if (result.alwaysShow.overflow > 0) failures.push(`Instellingen met open bron: overloop ${result.alwaysShow.overflow}px`);

// Lezeracties. De API wordt opgehouden om het directe sluiten vóór het antwoord te controleren.
await open("/?tab=latest", ".reading-list > li");
const actions = [];
let unblock;
async function trackActions() {
  await page.route("**/api/reading/articles/*/state", async (route) => {
    const { action } = route.request().postDataJSON();
    actions.push(action);
    if (action === "save" || action === "read") {
      await new Promise((resolve) => { unblock = resolve; });
    }
    await route.continue();
  });
}
await trackActions();
let reader = page.locator(".reading-article-dialog");
let toast = page.locator('.reading-notice-slot[data-compact="true"]');
let listLinks = page.locator(".reading-list .story-link");

async function scrollToEnd() {
  await reader.evaluate(async (dialog) => {
    const scrolled = new Promise((resolve) => dialog.addEventListener("scroll", resolve, { once: true }));
    dialog.scrollTop = dialog.scrollHeight;
    await scrolled;
  });
}

async function actInReader(button, name, options = {}) {
  const before = actions.length;
  const request = page.waitForRequest((req) => req.url().endsWith("/state"));
  await button.click();
  await request;
  await reader.waitFor({ state: "hidden" });
  await page.waitForFunction(() => document.activeElement?.matches(".story-link, .reading-page"));
  const focus = await page.evaluate(() => document.activeElement?.textContent?.trim());
  assert.equal(focus, options.focus);
  if (!options.replaces) assert.equal(await toast.count(), 0);
  assert.ok(unblock, "API-aanroep wacht nog");
  unblock();
  unblock = undefined;
  await toast.waitFor();
  await page.waitForFunction(
    (label) => document.querySelector('.reading-notice-slot[data-compact="true"] p')
      ?.firstChild?.textContent?.trim() === label, name,
  );
  assert.deepEqual(actions.slice(before), [options.action]);
  assert.equal(await toast.getByRole("button", { name: "Ongedaan maken" }).count(), 1);
}

async function toastMetrics() {
  return toast.evaluate((slot) => {
    const pill = slot.querySelector(".reading-notice");
    const undo = pill.querySelector("button");
    const rect = pill.getBoundingClientRect();
    const nav = document.querySelector(".mobile-nav").getBoundingClientRect();
    const hit = undo.getBoundingClientRect();
    const background = getComputedStyle(pill, "::before");
    return {
      visualHeight: rect.height - parseFloat(background.top) - parseFloat(background.bottom),
      width: rect.width, center: (rect.left + rect.right) / 2,
      bottomGap: nav.top - rect.bottom, fontSize: getComputedStyle(pill).fontSize,
      target: [hit.width, hit.height], background: background.backgroundColor,
      shadow: getComputedStyle(pill).boxShadow, status: slot.getAttribute("role"),
      live: slot.getAttribute("aria-live"), overflowX: document.documentElement.scrollWidth - innerWidth,
    };
  });
}
result.reader = {};
const first = (await listLinks.nth(0).textContent()).trim();
const next = (await listLinks.nth(1).textContent()).trim();
await listLinks.nth(0).click();
await reader.locator("footer").getByRole("button", { name: "Later lezen" }).waitFor();
await reader.getByText("Een verzonnen bijschrift", { exact: true }).waitFor();
assert.equal(await reader.locator("figure img").count(), 1);
await scrollToEnd();
await actInReader(reader.locator("footer").getByRole("button", { name: "Later lezen" }),
  "Bewaard", { action: "save", focus: first });
result.reader.savedToast = await toastMetrics();
const saved = await (await page.request.get(`${BASE}/api/reading/articles?view=saved`)).json();
assert.ok(saved.items.some((story) => story.title === first && story.saved && !story.read));
const undoButton = toast.getByRole("button", { name: "Ongedaan maken" });
await undoButton.focus();
await page.waitForTimeout(3300);
assert.ok(await toast.isVisible(), "toast blijft zichtbaar zolang de link focus heeft");
const undoResponse = page.waitForResponse((response) =>
  response.url().endsWith("/state") && response.request().postDataJSON()?.action === "unsave"
);
await undoButton.click();
await undoResponse;
await toast.waitFor({ state: "hidden" });

await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
await page.evaluate(() => document.documentElement.setAttribute("data-theme", "dark"));
await listLinks.nth(0).click();
await reader.locator("footer").getByRole("button", { name: "Gelezen" }).waitFor();
await scrollToEnd();
await actInReader(reader.locator("footer").getByRole("button", { name: "Gelezen" }),
  "Gelezen", { action: "read", focus: next });
result.reader.readToast = await toastMetrics();
assert.equal(await toast.locator(".reading-notice").evaluate((pill) => getComputedStyle(pill).animationName), "none");
await toast.waitFor({ state: "hidden", timeout: 5000 });
assert.notEqual((await listLinks.nth(0).textContent()).trim(), first);
assert.notEqual(result.reader.savedToast.background, result.reader.readToast.background);
for (const metrics of [result.reader.savedToast, result.reader.readToast]) {
  assert.ok(metrics.visualHeight >= 36 && metrics.visualHeight <= 40);
  assert.ok(metrics.width < 230 && Math.abs(metrics.center - 195) < 2);
  assert.ok(metrics.bottomGap >= 0 && metrics.bottomGap <= 18);
  assert.ok(metrics.target.every((dimension) => dimension >= 44));
  assert.equal(metrics.overflowX, 0);
  assert.equal(metrics.fontSize, "14px");
  assert.equal(metrics.shadow, "none");
  assert.equal(metrics.status, "status");
  assert.equal(metrics.live, "polite");
}
// Bovenste knoppen op desktop, automatisch gelezen sluiten, vervangen en pauzeren bij hover.
const desktopContext = await browser.newContext({
  viewport: { width: 1280, height: 900 }, locale: "nl-NL", serviceWorkers: "block",
});
await desktopContext.addCookies([{ name: "lezen_session", value: "meting", url: BASE }]);
page = await desktopContext.newPage();
page.setDefaultTimeout(10_000);
await trackActions();
reader = page.locator(".reading-article-dialog");
toast = page.locator('.reading-notice-slot[data-compact="true"]');
listLinks = page.locator(".reading-list .story-link");
await open("/?tab=latest", ".reading-list > li");
const desktopNext = (await listLinks.nth(1).textContent()).trim();
const top = reader.locator(".reading-actions");
await listLinks.nth(0).click();
await top.getByRole("button", { name: "Gelezen", exact: true }).waitFor();
await scrollToEnd();
await actInReader(reader.getByRole("button", { name: "Sluiten" }),
  "Gelezen", { action: "read", focus: desktopNext });
await listLinks.nth(0).click();
await actInReader(top.getByRole("button", { name: "Later lezen", exact: true }),
  "Bewaard", { action: "save", focus: desktopNext, replaces: true });
const desktopToast = await toast.locator("p").boundingBox();
assert.ok(desktopToast.width < 230);
assert.ok(Math.abs(desktopToast.x + desktopToast.width / 2 - 640) < 2);
await toast.locator("p").hover();
await page.waitForTimeout(3300);
assert.ok(await toast.isVisible(), "toast blijft zichtbaar bij hover");
await page.mouse.move(10, 10);
await toast.waitFor({ state: "hidden", timeout: 5000 });

await listLinks.nth(0).click();
const unsave = page.waitForResponse((response) =>
  response.url().endsWith("/state") && response.request().postDataJSON()?.action === "unsave"
);
await top.getByRole("button", { name: "Later lezen", pressed: true }).click();
await unsave;
assert.ok(await reader.isVisible());
await top.getByRole("button", { name: "Later lezen", pressed: false }).waitFor();
const desktopAfter = (await listLinks.nth(1).textContent()).trim();
await actInReader(top.getByRole("button", { name: "Gelezen", exact: true }),
  "Gelezen", { action: "read", focus: desktopAfter });
await open("/?tab=read", ".reading-list > li");
await listLinks.first().click();
const unread = page.waitForResponse((response) =>
  response.url().endsWith("/state") && response.request().postDataJSON()?.action === "unread"
);
await top.getByRole("button", { name: "Gelezen", pressed: true }).click();
await unread;
assert.ok(await reader.isVisible());
await top.getByRole("button", { name: "Gelezen", pressed: false }).waitFor();
result.reader.actions = actions;

// Liveblog: rustig label op de kaart, updates nieuwste eerst, vijf zichtbaar, oudere op verzoek,
// aanraakdoelen van 44 px en niet automatisch gelezen bij sluiten.
page = mobilePage;
reader = page.locator(".reading-article-dialog");
await page.setViewportSize({ width: 390, height: 844 });
await page.emulateMedia({ colorScheme: "light", reducedMotion: "no-preference" });
await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
const liveStates = [];
await page.route("**/api/reading/articles/*/state", async (route) => {
  liveStates.push(route.request().postDataJSON().action);
  await route.continue();
});
await open("/?tab=latest", ".reading-list > li");
const liveCard = page.locator(".reading-list > li").filter({ hasText: "LIVE | Storm trekt" });
result.liveblog = await liveCard.evaluate((li) => {
  const label = li.querySelector(".story-live");
  const time = li.querySelector(".story-meta time");
  return {
    label: label?.textContent?.replace(/[·\s]+/g, " ").trim() ?? null,
    labelColor: label ? getComputedStyle(label).color : null,
    timeColor: time ? getComputedStyle(time).color : null,
    labels: document.querySelectorAll(".reading-list .story-live").length,
  };
});
assert.equal(result.liveblog.label, "Liveblog");
assert.equal(result.liveblog.labelColor, result.liveblog.timeColor);
await liveCard.locator(".story-link").click();
await reader.waitFor();
await page.locator(".liveblog-update").first().waitFor();
const liveMetrics = () => page.evaluate(() => ({
  updates: document.querySelectorAll(".liveblog-update").length,
  first: document.querySelector(".liveblog-title")?.textContent ?? null,
  overflowX: document.documentElement.scrollWidth - innerWidth,
  dialogOverflow: (() => {
    const dialog = document.querySelector(".reading-article-dialog");
    return dialog ? dialog.scrollWidth - dialog.clientWidth : null;
  })(),
  stale: document.querySelector(".liveblog-stale span")?.textContent ?? null,
  smallTargets: [...document.querySelectorAll(".liveblog-toggle, .liveblog-more, .liveblog-stale button")]
    .map((el) => el.getBoundingClientRect()).filter((r) => r.height < 44 || r.width < 44).length,
  meta: document.querySelector(".reading-meta")?.textContent ?? "",
}));
result.liveblog.reader = await liveMetrics();
await page.screenshot({ path: `${OUT}/liveblog.png` });
assert.equal(result.liveblog.reader.updates, 5);
assert.match(result.liveblog.reader.stale ?? "", /^Bijwerken lukte niet · stand van \d{2}:\d{2}$/);
assert.equal(result.liveblog.reader.first, "Code oranje verlengd tot vanavond");
assert.ok(result.liveblog.reader.meta.includes("Liveblog") && !result.liveblog.reader.meta.includes("leestijd"));
assert.equal(result.liveblog.reader.smallTargets, 0);
const toggle = page.locator(".liveblog-toggle").first();
await toggle.click();
assert.equal(await toggle.getAttribute("aria-expanded"), "true");
await page.getByRole("button", { name: "Oudere updates tonen (7)" }).click();
result.liveblog.afterOlder = await liveMetrics();
assert.equal(result.liveblog.afterOlder.updates, 12);
assert.equal(await page.getByRole("button", { name: /Oudere updates tonen/ }).count(), 0);
for (const metrics of [result.liveblog.reader, result.liveblog.afterOlder]) {
  if (metrics.overflowX > 0 || metrics.dialogOverflow > 0)
    failures.push(`liveblog: overloop ${metrics.overflowX}px / ${metrics.dialogOverflow}px`);
}
await scrollToEnd();
await page.waitForTimeout(1700);
await reader.locator("footer").getByRole("button", { name: "Terug" }).click();
await reader.waitFor({ state: "hidden" });
await page.waitForTimeout(300);
result.liveblog.statesAfterClose = [...liveStates];
assert.ok(!liveStates.includes("read"), "een liveblog wordt niet automatisch gelezen");
await liveCard.waitFor();
await page.unroute("**/api/reading/articles/*/state");

// Leesvoortgang: de balk onder de kop van de lezer volgt het scrollen (eigen context).
result.progress = {};
for (const theme of ["light", "dark"]) {
  const progressContext = await browser.newContext({
    ...devices["iPhone 13"], locale: "nl-NL", timezoneId: "Europe/Amsterdam", serviceWorkers: "block",
    colorScheme: theme,
  });
  await progressContext.addCookies([{ name: "lezen_session", value: "meting", url: BASE }]);
  const tab = await progressContext.newPage();
  tab.setDefaultTimeout(10_000);
  await tab.goto(`${BASE}/?tab=latest`, { waitUntil: "networkidle" });
  await tab.locator(".reading-list > li").filter({ hasNotText: "Liveblog" }).locator(".story-link").first().click();
  const dialog = tab.locator(".reading-article-dialog");
  await dialog.locator(".reading-article-text p").first().waitFor();
  const measure = () => dialog.evaluate((element) => {
    const bar = element.querySelector(".reading-progress");
    const header = element.querySelector(":scope > header").getBoundingClientRect();
    const rect = bar.getBoundingClientRect();
    const room = element.scrollHeight - element.clientHeight;
    return {
      fraction: Math.round((rect.width / header.width) * 100) / 100,
      // De verhouding op het meetmoment: groeit de tekst na het scrollen (foto, volledige tekst),
      // dan moet de balk meegroeien in plaats van op de oude waarde te blijven staan.
      expected: room > 0 ? Math.round((element.scrollTop / room) * 100) / 100 : 0,
      atHeaderBottom: Math.abs(rect.bottom - header.bottom) <= 1,
      visibleTop: rect.top >= 0,
      color: getComputedStyle(bar).backgroundColor,
    };
  });
  const scrollTo = (share) => dialog.evaluate(async (element, part) => {
    element.scrollTop = (element.scrollHeight - element.clientHeight) * part;
    await new Promise((resolve) => setTimeout(resolve, 250));
  }, share);
  const start = await measure();
  await scrollTo(0.5);
  const middle = await measure();
  await scrollTo(1);
  const end = await measure();
  await tab.screenshot({ path: `${OUT}/voortgang-${theme}.png` });
  result.progress[theme] = { start, middle, end };
  await progressContext.close();
  if (start.fraction !== 0) failures.push(`voortgang ${theme}: begint op ${start.fraction}`);
  if (Math.abs(middle.fraction - middle.expected) > 0.05 || middle.expected < 0.2) {
    failures.push(`voortgang ${theme}: halverwege ${middle.fraction} (verwacht ${middle.expected})`);
  }
  if (end.fraction < 0.99) failures.push(`voortgang ${theme}: onderaan ${end.fraction}`);
  if (!end.atHeaderBottom || !end.visibleTop) failures.push(`voortgang ${theme}: balk niet onder de kop`);
}

// Widget op beginscherm: deep link uit de widget en de sectie in Instellingen.
result.widget = {};
const deepId = "00000000-0000-4000-8000-000000000003";
await page.goto(`${BASE}/?artikel=${deepId}`, { waitUntil: "networkidle" });
reader = page.locator(".reading-article-dialog");
await reader.waitFor();
result.widget.deepLink = {
  title: (await reader.locator("h1, h2").first().textContent())?.trim(),
  address: new URL(page.url()).search,
};
assert.equal(result.widget.deepLink.address, "", "?artikel= verdwijnt uit het adres");
await reader.locator("footer").getByRole("button", { name: "Terug" }).click();
await reader.waitFor({ state: "hidden" });
for (const theme of ["light", "dark"]) {
  await page.emulateMedia({ colorScheme: theme });
  await open("/instellingen#widget", "#widget-titel");
  const section = page.locator("#widget");
  if (theme === "light") {
    await section.getByRole("button", { name: "Widgetcode maken" }).click();
    await section.locator(".widget-token-new input").waitFor();
  }
  await section.scrollIntoViewIfNeeded();
  const metrics = await section.evaluate((el) => ({
    overflowX: document.documentElement.scrollWidth - innerWidth,
    small: [...el.querySelectorAll("button, summary, input")]
      .map((node) => node.getBoundingClientRect())
      .filter((r) => r.width > 0 && r.height < 44).length,
    inputFont: el.querySelector("input") ? getComputedStyle(el.querySelector("input")).fontSize : null,
    background: getComputedStyle(el).backgroundColor,
  }));
  result.widget[theme] = metrics;
  await section.screenshot({ path: `${OUT}/widget-${theme}.png` });
  if (metrics.overflowX > 0) failures.push(`widget ${theme}: overloop ${metrics.overflowX}px`);
  if (metrics.small > 0) failures.push(`widget ${theme}: ${metrics.small} aanraakdoelen kleiner dan 44px`);
  if (metrics.inputFont !== "16px") failures.push(`widget ${theme}: invoer ${metrics.inputFont}`);
}
assert.ok(await page.locator("#widget .mailbox-list li").count() === 1);
assert.ok(await page.getByRole("button", { name: "Script kopiëren" }).isEnabled());

// Ingelogde apparaten (Instellingen › Account): lijst, één apparaat uitloggen, overal anders.
result.devices = {};
for (const theme of ["light", "dark"]) {
  await page.emulateMedia({ colorScheme: theme });
  await open("/instellingen", "#apparaten-titel");
  const list = page.locator(".device-list");
  await list.waitFor();
  await list.scrollIntoViewIfNeeded();
  const metrics = await page.evaluate(() => {
    const list = document.querySelector(".device-list");
    const buttons = [...list.querySelectorAll("button"),
      ...[...document.querySelectorAll("button")].filter((b) => b.textContent?.includes("Overal anders uitloggen"))];
    return {
      overflowX: document.documentElement.scrollWidth - innerWidth,
      rows: list.querySelectorAll("li").length,
      first: list.querySelector("li strong")?.textContent?.trim(),
      small: buttons.map((b) => b.getBoundingClientRect()).filter((r) => r.width > 0 && r.height < 44).length,
    };
  });
  result.devices[theme] = metrics;
  await list.screenshot({ path: `${OUT}/apparaten-${theme}.png` });
  if (metrics.overflowX > 0) failures.push(`apparaten ${theme}: overloop ${metrics.overflowX}px`);
  if (metrics.small > 0) failures.push(`apparaten ${theme}: ${metrics.small} knoppen kleiner dan 44px`);
  if (theme === "light") {
    if (metrics.rows !== 3 || !metrics.first?.startsWith("Chrome op Mac")) failures.push(`apparaten: lijst ${JSON.stringify(metrics)}`);
    await page.getByRole("button", { name: "Safari op iPhone uitloggen" }).click();
    await page.getByText("Safari op iPhone is uitgelogd.").waitFor();
    await page.waitForFunction(() => document.querySelectorAll(".device-list li").length === 2);
    await page.getByRole("button", { name: "Overal anders uitloggen" }).click();
    await page.getByText("1 ander apparaat is uitgelogd.").waitFor();
    await page.waitForFunction(() => document.querySelectorAll(".device-list li").length === 1);
    if (await page.getByRole("button", { name: "Overal anders uitloggen" }).count()) failures.push("apparaten: knop blijft staan");
  }
}

// "Volgende" onderaan de lezer: uitgelezen artikel wordt gelezen, het volgende opent en bij
// sluiten staat de focus op dat volgende verhaal. Eigen context, los van de stappen hierboven.
result.next = {};
for (const theme of ["light", "dark"]) {
  const nextContext = await browser.newContext({
    ...devices["iPhone 13"], locale: "nl-NL", timezoneId: "Europe/Amsterdam", serviceWorkers: "block",
    colorScheme: theme,
  });
  await nextContext.addCookies([{ name: "lezen_session", value: "meting", url: BASE }]);
  const tab = await nextContext.newPage();
  tab.setDefaultTimeout(10_000);
  const states = [];
  tab.on("request", (req) => {
    if (req.method() === "POST" && req.url().endsWith("/state")) {
      states.push(`${req.url().split("/").at(-2)}:${JSON.parse(req.postData() ?? "{}").action}`);
    }
  });
  await tab.goto(`${BASE}/?tab=latest`, { waitUntil: "networkidle" });
  const links = tab.locator(".reading-list .story-link");
  await links.first().waitFor();
  const titles = (await links.allTextContents()).map((title) => title.trim());
  // Een gewoon artikel (een liveblog wordt bewust niet automatisch gelezen).
  const start = tab.locator(".reading-list > li").filter({ hasNotText: "Liveblog" }).locator(".story-link").first();
  const firstId = await start.evaluate((link) => link.closest("[id^='story-']").id.slice(6));
  const startTitle = (await start.textContent()).trim();
  await start.click();
  const dialog = tab.locator(".reading-article-dialog");
  const nextLink = dialog.locator(".reading-next-link");
  await nextLink.waitFor();
  const nextTitle = (await nextLink.locator(".reading-next-title").textContent()).trim();
  await dialog.evaluate(async (element) => {
    const scrolled = new Promise((resolve) => element.addEventListener("scroll", resolve, { once: true }));
    element.scrollTop = element.scrollHeight;
    await scrolled;
  });
  await tab.waitForTimeout(300);
  const metrics = await nextLink.evaluate((button) => {
    const dialog = button.closest("dialog");
    dialog.scrollTop = dialog.scrollHeight;
    const rect = button.getBoundingClientRect();
    const footer = dialog.querySelector("footer").getBoundingClientRect();
    return {
      height: rect.height, right: rect.right, width: innerWidth, coveredByFooter: rect.bottom - footer.top,
      overflowX: document.documentElement.scrollWidth - innerWidth,
      background: getComputedStyle(button).backgroundColor, color: getComputedStyle(button).color,
    };
  });
  await tab.screenshot({ path: `${OUT}/volgende-${theme}.png` });
  await nextLink.click();
  await tab.waitForFunction(
    (title) => document.querySelector(".reading-article-dialog > header h2")?.textContent?.trim() === title,
    nextTitle,
  );
  await tab.waitForTimeout(300);
  await dialog.locator("footer").getByRole("button", { name: "Terug" }).click();
  await dialog.waitFor({ state: "hidden" });
  await tab.waitForTimeout(400);
  const focus = await tab.evaluate(() => document.activeElement?.textContent?.trim().slice(0, 80) ?? null);
  result.next[theme] = { ...metrics, nextTitle, focus, states };
  await nextContext.close();
  if (titles.indexOf(nextTitle) <= titles.indexOf(startTitle)) {
    failures.push(`volgende ${theme}: ${nextTitle} staat niet verderop in de lijst`);
  }
  if (metrics.height < 44) failures.push(`volgende ${theme}: knop ${metrics.height}px hoog`);
  if (metrics.coveredByFooter > 0) failures.push(`volgende ${theme}: knop valt onder de voetbalk`);
  if (metrics.overflowX > 0 || metrics.right > metrics.width) failures.push(`volgende ${theme}: overloop`);
  if (!states.includes(`${firstId}:read`)) failures.push(`volgende ${theme}: uitgelezen artikel niet gelezen (${states})`);
  if (focus !== nextTitle) failures.push(`volgende ${theme}: focus op ${focus}, niet op ${nextTitle}`);
}
await page.emulateMedia({ colorScheme: "light" });
// Headless WebKit crasht bij het wijzigen van de viewport op een ver gescrolde pagina.
await page.evaluate(() => window.scrollTo(0, 0));

// "Alles hierboven gelezen" onderaan Nieuwste, met Ongedaan maken (eigen context).
result.allRead = {};
for (const theme of ["light", "dark"]) {
  const allContext = await browser.newContext({
    ...devices["iPhone 13"], locale: "nl-NL", timezoneId: "Europe/Amsterdam", serviceWorkers: "block",
    colorScheme: theme,
  });
  await allContext.addCookies([{ name: "lezen_session", value: "meting", url: BASE }]);
  const tab = await allContext.newPage();
  tab.setDefaultTimeout(10_000);
  await tab.goto(`${BASE}/?tab=latest`, { waitUntil: "networkidle" });
  const links = tab.locator(".reading-list .story-link");
  await links.first().waitFor();
  const storyIds = () => tab.locator(".reading-list .story-title").evaluateAll((titles) => titles.map((t) => t.id));
  const before = await storyIds();
  const button = tab.locator(".reading-all-read");
  await button.scrollIntoViewIfNeeded();
  const metrics = await button.evaluate((element) => {
    const rect = element.getBoundingClientRect();
    const nav = document.querySelector(".mobile-nav").getBoundingClientRect();
    return {
      label: element.textContent.trim(), height: rect.height, width: rect.width,
      overflowX: document.documentElement.scrollWidth - innerWidth,
      clearOfNav: rect.bottom <= nav.top || rect.top >= nav.bottom,
    };
  });
  await tab.screenshot({ path: `${OUT}/alles-gelezen-${theme}.png` });
  await button.click();
  const toast = tab.locator('.reading-notice-slot[data-compact="true"] .reading-notice');
  await toast.waitFor();
  const toastText = (await toast.textContent()).trim();
  await tab.waitForLoadState("networkidle");
  await links.first().waitFor();
  const after = await storyIds();
  await toast.getByRole("button", { name: "Ongedaan maken" }).click();
  await tab.waitForFunction(
    (first) => document.querySelector(".reading-list .story-title")?.id === first, before[0],
  );
  const restored = await storyIds();
  result.allRead[theme] = { ...metrics, toastText, before: before.length, after: after.length };
  await allContext.close();
  if (metrics.label !== `Alles hierboven gelezen (${before.length})`) failures.push(`alles gelezen ${theme}: label ${metrics.label}`);
  if (metrics.height < 44) failures.push(`alles gelezen ${theme}: knop ${metrics.height}px hoog`);
  if (metrics.overflowX > 0) failures.push(`alles gelezen ${theme}: overloop`);
  if (!toastText.startsWith(`${before.length} gelezen`)) failures.push(`alles gelezen ${theme}: melding ${toastText}`);
  if (after.some((id) => before.includes(id))) failures.push(`alles gelezen ${theme}: gelezen artikelen staan er nog`);
  if (restored.slice(0, before.length).join("|") !== before.join("|")) failures.push(`alles gelezen ${theme}: Ongedaan maken herstelt de lijst niet`);
}

// Verder lezen waar je was: halverwege sluiten, opnieuw openen, knop gebruiken. Eigen context.
result.resume = {};
for (const theme of ["light", "dark"]) {
  const resumeContext = await browser.newContext({
    ...devices["iPhone 13"], locale: "nl-NL", timezoneId: "Europe/Amsterdam", serviceWorkers: "block",
    colorScheme: theme,
  });
  await resumeContext.addCookies([{ name: "lezen_session", value: "meting", url: BASE }]);
  const tab = await resumeContext.newPage();
  tab.setDefaultTimeout(10_000);
  await tab.goto(`${BASE}/?tab=latest`, { waitUntil: "networkidle" });
  const link = tab.locator(".reading-list > li").filter({ hasNotText: "Liveblog" }).locator(".story-link").first();
  const dialog = tab.locator(".reading-article-dialog");
  await link.click();
  await dialog.locator(".reading-article-text p").first().waitFor();
  await tab.waitForLoadState("networkidle");
  const firstOpen = await tab.locator(".reading-resume").count();
  await dialog.evaluate(async (element) => {
    element.scrollTop = (element.scrollHeight - element.clientHeight) * 0.5;
    await new Promise((resolve) => setTimeout(resolve, 250));
  });
  await dialog.locator("footer").getByRole("button", { name: "Terug" }).click();
  await dialog.waitFor({ state: "hidden" });
  const stored = await tab.evaluate(() => localStorage.getItem("lezen-positie"));
  await link.click();
  const button = tab.locator(".reading-resume button");
  await button.waitFor();
  const metrics = await button.evaluate((el) => ({
    label: el.textContent?.trim(),
    height: el.getBoundingClientRect().height,
    overflowX: document.documentElement.scrollWidth - innerWidth,
  }));
  await tab.screenshot({ path: `${OUT}/verder-lezen-${theme}.png` });
  await button.click();
  await tab.waitForTimeout(300);
  const after = await dialog.evaluate((element) => ({
    fraction: Math.round((element.scrollTop / (element.scrollHeight - element.clientHeight)) * 100) / 100,
    buttonGone: !document.querySelector(".reading-resume"),
  }));
  result.resume[theme] = { firstOpen, stored: Boolean(stored), ...metrics, ...after };
  await resumeContext.close();
  if (firstOpen !== 0) failures.push(`verder lezen ${theme}: knop al bij eerste keer openen`);
  if (!/^Verder lezen waar je was \((4[5-9]|5[0-5])%\)$/.test(metrics.label ?? "")) failures.push(`verder lezen ${theme}: label ${metrics.label}`);
  if (metrics.height < 44) failures.push(`verder lezen ${theme}: knop ${metrics.height}px hoog`);
  if (metrics.overflowX > 0) failures.push(`verder lezen ${theme}: overloop`);
  if (Math.abs(after.fraction - 0.5) > 0.06 || !after.buttonGone) failures.push(`verder lezen ${theme}: sprong naar ${after.fraction}`);
}

// Zoeken met meer dan acht woorden: de melding staat onder het veld, zonder overloop.
result.searchNote = {};
for (const theme of ["light", "dark"]) {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ colorScheme: theme });
  await open("/?tab=latest&q=een%20twee%20drie%20vier%20vijf%20zes%20zeven%20acht%20negen", ".reading-list > li");
  const note = page.locator("#zoek-melding");
  await note.waitFor();
  const metrics = await page.evaluate(() => ({
    text: document.querySelector("#zoek-melding")?.textContent ?? "",
    described: document.querySelector(".reading-search input")?.getAttribute("aria-describedby"),
    maxLength: document.querySelector(".reading-search input")?.maxLength,
    overflowX: document.documentElement.scrollWidth - innerWidth,
  }));
  result.searchNote[theme] = metrics;
  if (!metrics.text.startsWith("Alleen de eerste 8 woorden")) failures.push(`zoekmelding ${theme}: ${metrics.text}`);
  if (metrics.described !== "zoek-melding" || metrics.maxLength !== 200) failures.push(`zoekmelding ${theme}: veld ${JSON.stringify(metrics)}`);
  if (metrics.overflowX > 0) failures.push(`zoekmelding ${theme}: overloop ${metrics.overflowX}px`);
}

result.additionalWidths = [];
for (const viewport of [{ width: 375, height: 667 }, { width: 360, height: 800 }]) {
  await page.setViewportSize(viewport);
  for (const theme of ["light", "dark"]) {
    await page.emulateMedia({ colorScheme: theme });
    for (const [path, ready] of [
      ["/?tab=sport", ".reading-list > li"], ["/instellingen", "#reading-interests"],
    ]) {
      await open(path, ready);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      result.additionalWidths.push({ viewport, theme, path, overflow });
      if (overflow > 0) failures.push(`${viewport.width}px ${theme} ${path}: overloop ${overflow}px`);
    }
  }
}

result.failures = failures;
console.log(JSON.stringify(result, null, 2));
await browser.close();
process.exit(failures.length ? 1 : 0);
