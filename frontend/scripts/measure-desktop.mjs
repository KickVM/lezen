/**
 * Desktopmeting in Playwright (standaard Chromium; BROWSERS=chromium,webkit voor beide) op
 * 1440 × 900, 1024 × 768 en 820 × 1180, in licht en donker. Controleert per weergave,
 * Instellingen en Inloggen: geen horizontale overloop, geen scriptfouten of mislukte
 * API-verzoeken, elke zichtbare knop/link/invoer heeft een naam, de kopnavigatie staat er en de
 * ondernavigatie van de telefoon is verborgen. Daarna de focus: na sluiten van de lezer (Escape
 * en ×) staat de focus weer op het artikel dat je opende.
 *
 * Vereist een draaiende `next start` met de nagemaakte backend (scripts/mock-backend.mjs), zie
 * docs/LEZEN.md (*Desktopmeting*). Draait ook zonder Docker:
 *   mkdir -p /tmp/pw && cd /tmp/pw && npm i -s playwright@1.49.1 && npx playwright install chromium
 *   BASE_URL=http://127.0.0.1:3100 OUT=/tmp/lezen-meting node <repo>/frontend/scripts/measure-desktop.mjs
 * Uitvoer: JSON op stdout en schermafbeeldingen in $OUT. Exitcode 1 bij een fout.
 */
import { mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";

// Playwright staat in de map waaruit je het script start (niet in de repo-afhankelijkheden).
const require = createRequire(join(process.cwd(), "noop.js"));
const playwright = require("playwright");

const BASE = process.env.BASE_URL || "http://127.0.0.1:3000";
const OUT = process.env.OUT || "/out";
const BROWSERS = (process.env.BROWSERS || "chromium").split(",").map((name) => name.trim());
const SIZES = [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 820, height: 1180 },
];
const PAGES = [
  "/", "/?tab=latest", "/?tab=sport", "/?tab=sources", "/?tab=saved", "/?tab=read", "/?tab=teletext",
  "/instellingen", "/inloggen",
];

await mkdir(OUT, { recursive: true });
const result = { pages: [], focus: [], failures: [] };
const fail = (message) => result.failures.push(message);

for (const browserName of BROWSERS) {
  const browser = await playwright[browserName].launch();
  for (const scheme of ["light", "dark"]) {
    for (const size of SIZES) {
      const context = await browser.newContext({
        viewport: size, colorScheme: scheme, locale: "nl-NL", timezoneId: "Europe/Amsterdam",
        serviceWorkers: "block",
      });
      const page = await context.newPage();
      page.setDefaultTimeout(10_000);
      let problems = [];
      page.on("pageerror", (error) => problems.push(`scriptfout: ${error.message}`));
      page.on("response", (response) => {
        const path = response.url().replace(BASE, "");
        // /api/auth/me zonder sessie op /inloggen is verwacht.
        if (response.status() >= 400 && path.startsWith("/api/") && path !== "/api/auth/me") {
          problems.push(`${response.status()} ${path}`);
        }
      });
      for (const path of PAGES) {
        if (path === "/inloggen") await context.clearCookies();
        else await context.addCookies([{ name: "lezen_session", value: "meting", url: BASE }]);
        problems = [];
        await page.goto(`${BASE}${path}`, { waitUntil: "networkidle" });
        await page.evaluate(() => document.fonts.ready);
        await page.waitForTimeout(150);
        const metrics = await page.evaluate(() => {
          const visible = (el) => {
            const rect = el.getBoundingClientRect();
            const style = getComputedStyle(el);
            return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden";
          };
          const nameOf = (el) =>
            (el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || el.innerText
              || el.getAttribute("title") || el.getAttribute("placeholder") || el.value
              || (el.labels && [...el.labels].map((label) => label.innerText).join(" ")) || "").trim();
          const unnamed = [...document.querySelectorAll("a[href], button, input:not([type=hidden]), select, textarea")]
            .filter(visible).filter((el) => !nameOf(el)).map((el) => el.outerHTML.slice(0, 100));
          const mobileNav = document.querySelector(".mobile-nav");
          return {
            overflowX: document.documentElement.scrollWidth - innerWidth,
            unnamed,
            mobileNavVisible: Boolean(mobileNav && visible(mobileNav)),
            headerLinks: document.querySelectorAll(".app-nav a, .app-header nav a").length,
          };
        });
        const tag = `${browserName}-${scheme}-${size.width}-${path.replace(/[/?=]/g, "_") || "root"}`;
        await page.screenshot({ path: `${OUT}/${tag}.png` });
        result.pages.push({ tag, ...metrics, problems: [...problems] });
        if (metrics.overflowX > 0) fail(`${tag}: horizontale overloop van ${metrics.overflowX}px`);
        if (metrics.unnamed.length) fail(`${tag}: elementen zonder naam: ${metrics.unnamed.join(" | ")}`);
        if (metrics.mobileNavVisible) fail(`${tag}: ondernavigatie van de telefoon zichtbaar`);
        if (path !== "/inloggen" && metrics.headerLinks === 0) fail(`${tag}: geen kopnavigatie`);
        for (const problem of problems) fail(`${tag}: ${problem}`);
      }

      // Focus terug op het geopende artikel na sluiten van de lezer (alleen op de breedste maat).
      if (size.width === SIZES[0].width) {
        await context.addCookies([{ name: "lezen_session", value: "meting", url: BASE }]);
        await page.goto(`${BASE}/?tab=latest`, { waitUntil: "networkidle" });
        await page.waitForTimeout(300);
        const link = page.locator(".reading-list > li button.story-link").nth(2);
        const title = await link.innerText();
        for (const how of ["Escape", "Sluiten"]) {
          await link.focus();
          await page.keyboard.press("Enter");
          await page.waitForSelector("dialog[open] .reading-article-content");
          await page.waitForTimeout(200);
          if (how === "Escape") await page.keyboard.press("Escape");
          else await page.locator("dialog[open] > header .icon-button").click();
          await page.waitForTimeout(250);
          const focused = await page.evaluate(() => ({
            tag: document.activeElement?.tagName ?? null,
            text: document.activeElement?.textContent ?? "",
          }));
          const ok = focused.text === title;
          result.focus.push({ browser: browserName, scheme, how, focused: focused.tag, ok });
          if (!ok) fail(`${browserName}-${scheme}: focus na sluiten met ${how} op ${focused.tag}, niet op het artikel`);
        }

        // Sneltoetsen in de lezer: n opent het volgende verhaal, s bewaart voor later en sluit.
        await link.focus();
        await page.keyboard.press("Enter");
        await page.waitForSelector("dialog[open] .reading-article-content");
        await page.waitForTimeout(200);
        const before = await page.locator("dialog[open] > header h2, dialog[open] > header h1").first().innerText();
        await page.keyboard.press("n");
        await page.waitForTimeout(400);
        const after = await page.locator("dialog[open] > header h2, dialog[open] > header h1").first().innerText();
        // De nagemaakte backend onthoudt over de rondes heen: was het al bewaard, dan zet s het terug.
        const saveButton = page.locator('dialog[open] footer button[aria-label="Later lezen"]');
        const wasSaved = (await saveButton.getAttribute("aria-pressed")) === "true";
        await page.keyboard.press("s");
        await page.waitForTimeout(400);
        const closed = (await page.locator("dialog[open]").count()) === 0;
        const toast = await page.locator("[role=status]").allInnerTexts();
        const nowSaved = closed ? null : (await saveButton.getAttribute("aria-pressed")) === "true";
        result.readerKeys = [...(result.readerKeys ?? []), { browser: browserName, scheme, moved: before !== after, wasSaved, closed }];
        if (before === after) fail(`${browserName}-${scheme}: n opende geen volgend verhaal`);
        if (!wasSaved && (!closed || !toast.some((text) => /Bewaard/.test(text)))) fail(`${browserName}-${scheme}: s bewaarde niet (${toast.join(" | ")})`);
        if (wasSaved && nowSaved !== false) fail(`${browserName}-${scheme}: s zette Later lezen niet uit`);
        if (!closed) await page.keyboard.press("Escape");
      }
      await context.close();
    }
  }
  await browser.close();
}

console.log(JSON.stringify(result, null, 1));
if (result.failures.length) {
  console.error(result.failures.join("\n"));
  process.exit(1);
}
