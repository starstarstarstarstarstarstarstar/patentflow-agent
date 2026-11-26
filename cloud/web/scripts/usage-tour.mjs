// Open the cost and latency page in a real (headless) browser, take one picture of it, and
// write down what its two tables said.
//
//   TOUR_ADMIN_EMAIL=.. TOUR_ADMIN_PASSWORD=.. node scripts/usage-tour.mjs OUT_FOLDER
//
// The service and the built front end must already be running (this script starts nothing).
// The address comes from TOUR_BASE (default http://127.0.0.1:8650), the browser from
// TOUR_CHROME, the admin's sign-in from TOUR_ADMIN_EMAIL / TOUR_ADMIN_PASSWORD: the same
// names scripts/dashboard-tour.mjs uses.
//
// It writes OUT_FOLDER/usage.png (the whole page) and OUT_FOLDER/usage.json. In the JSON,
// `by_day.rows` and `recent.rows` are the tables as text: an array of rows, each an array of
// cell texts, in the order of `header`. The picture is for a person (or an AI) to LOOK at;
// this script judges nothing but "did the page appear", and it works out no number.
import { mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright-core";

const [out] = process.argv.slice(2);
const adminEmail = process.env.TOUR_ADMIN_EMAIL;
const adminPassword = process.env.TOUR_ADMIN_PASSWORD;
if (!out || !adminEmail || !adminPassword) {
  console.error("usage: TOUR_ADMIN_EMAIL=.. TOUR_ADMIN_PASSWORD=.. node scripts/usage-tour.mjs OUT_FOLDER");
  process.exit(2);
}
const BASE = process.env.TOUR_BASE ?? "http://127.0.0.1:8650";
const CHROME =
  process.env.TOUR_CHROME ?? join(homedir(), ".cache/ms-playwright/chromium-1243/chrome-linux64/chrome");
const EMPTY_WORDS = "Nothing was recorded in this period.";
mkdirSync(out, { recursive: true });

const seen = { shots: [], console: [], failedRequests: [] };
const browser = await chromium.launch({ executablePath: CHROME, headless: true });
// 1500 wide: the page gives its tables up to that much room (`main.wide` in styles.css).
const context = await browser.newContext({ viewport: { width: 1500, height: 900 } });
const page = await context.newPage();
page.on("console", (m) => ["error", "warning"].includes(m.type()) && seen.console.push(`${m.type()}: ${m.text()}`));
page.on("pageerror", (e) => seen.console.push(`pageerror: ${e.message}`));
page.on("response", (r) => {
  const path = new URL(r.url()).pathname;
  if (r.status() >= 400) seen.failedRequests.push(`${r.status()} ${r.request().method()} ${path}`);
});

async function shot(name) {
  // fullPage: the whole page from top to bottom, not only what fits in the window.
  await page.screenshot({ path: join(out, `${name}.png`), fullPage: true });
  seen.shots.push(`${name}.png`);
}

/** The page as text, read in the browser. Nothing is added up, sorted or left out. */
async function readPage() {
  return page.evaluate(() => {
    // innerText is the text a reader sees (textContent would also give hidden text).
    const text = (el) => (el?.innerText ?? "").replace(/\s+/g, " ").trim();
    const table = (id) => {
      const found = document.getElementById(id);
      if (!found) return { shown: false, header: [], rows: [] };
      return {
        shown: true,
        header: [...found.querySelectorAll("thead th")].map(text),
        rows: [...found.querySelectorAll("tbody tr")].map((row) => [...row.children].map(text)),
      };
    };
    return {
      address: window.location.pathname,
      heading: text(document.querySelector("main h1")),
      // 1500 px wide window: true means a table is wider than its card and part of it is
      // only reachable by scrolling sideways, so it is NOT all in the picture.
      tableCutOff: [...document.querySelectorAll(".scroll")].some((box) => box.scrollWidth > box.clientWidth),
      period: text(document.querySelector("#usage-days option:checked")),
      intro: [...document.querySelectorAll("main > p")].map(text),
      definitions: [...document.querySelectorAll("dl.definitions > div")].map((item) => ({
        title: text(item.querySelector("dt")),
        words: text(item.querySelector("dd")),
      })),
      by_day: table("usage-by-day"),
      recent: table("usage-recent"),
    };
  });
}

try {
  // 1. Sign in as the admin. Asking for /usage without a session leads to the sign-in form.
  await page.goto(`${BASE}/usage`);
  await page.getByRole("heading", { name: "Sign in" }).waitFor();
  await page.getByLabel("Email").fill(adminEmail);
  await page.getByLabel("Password").fill(adminPassword);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Cost and latency" }).waitFor();

  // 2. The page, reached through the navigation like a person would.
  await page.getByRole("link", { name: "Cost and latency" }).click();
  await page.getByRole("heading", { name: "Cost and latency", level: 1 }).waitFor();
  // Loaded = the first table is there, or the words that stand in its place.
  await page.locator("#usage-by-day").or(page.getByText(EMPTY_WORDS)).first().waitFor();

  Object.assign(seen, await readPage());
  seen.emptyWordsShown = (await page.getByText(EMPTY_WORDS).count()) > 0;
  await shot("usage");
  seen.ok = true;
} catch (error) {
  seen.ok = false;
  seen.error = String(error);
  await shot("99-where-it-stopped").catch(() => undefined);
} finally {
  writeFileSync(join(out, "usage.json"), `${JSON.stringify(seen, null, 2)}\n`);
  await browser.close();
}
console.log(JSON.stringify({ ok: seen.ok, shots: seen.shots.length, error: seen.error }, null, 2));
process.exit(seen.ok ? 0 : 1);
