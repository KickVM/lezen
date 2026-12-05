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
import { devices, webkit } from "playwright";

const BASE = process.env.BASE_URL || "http://127.0.0.1:3000";
const OUT = process.env.OUT || "/out";
const VIEWS = ["foryou", "latest", "sources", "saved", "read"];

const browser = await webkit.launch();
const context = await browser.newContext({ ...devices["iPhone 13"], locale: "nl-NL", timezoneId: "Europe/Amsterdam" });
await context.addCookies([{ name: "lezen_session", value: "meting", url: BASE }]);
const page = await context.newPage();
const result = { viewport: page.viewportSize(), views: {}, nav: [], teletext: {} };
const failures = [];

async function open(path, ready) {
  await page.goto(`${BASE}${path}`, { waitUntil: "networkidle" });
  await page.waitForSelector(ready, { timeout: 15_000 });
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

result.failures = failures;
console.log(JSON.stringify(result, null, 2));
await browser.close();
process.exit(failures.length ? 1 : 0);
