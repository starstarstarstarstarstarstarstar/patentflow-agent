// Drive the evaluation dashboard in a real (headless) browser and take a picture of each screen.
//
//   node scripts/dashboard-tour.mjs OUT_FOLDER
//
// Started by benchmarks/cloud/dashboard_tour.sh, which runs the service on a COPY of the
// registered EvalBench runs and serves the built front end. The run ids to open come in the
// variable TOUR_RUNS (JSON), the admin's sign-in in TOUR_ADMIN_EMAIL / TOUR_ADMIN_PASSWORD.
// It writes what it read off the page to OUT_FOLDER/dashboard.json. The pictures are for a
// person (or an AI) to LOOK at; this script judges nothing but "did the screen appear".
import { randomBytes } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright-core";

const [out] = process.argv.slice(2);
const runs = JSON.parse(process.env.TOUR_RUNS ?? "{}");
const adminEmail = process.env.TOUR_ADMIN_EMAIL;
const adminPassword = process.env.TOUR_ADMIN_PASSWORD;
if (!out || !adminEmail || !adminPassword) {
  console.error("usage: TOUR_ADMIN_EMAIL=.. TOUR_ADMIN_PASSWORD=.. TOUR_RUNS=.. node scripts/dashboard-tour.mjs OUT_FOLDER");
  process.exit(2);
}
const BASE = process.env.TOUR_BASE ?? "http://127.0.0.1:8650";
const CHROME =
  process.env.TOUR_CHROME ?? join(homedir(), ".cache/ms-playwright/chromium-1243/chrome-linux64/chrome");
mkdirSync(out, { recursive: true });

const seen = { shots: [], notes: {}, console: [], failedRequests: [], runs };
const browser = await chromium.launch({ executablePath: CHROME, headless: true });
const context = await browser.newContext({ viewport: { width: 1360, height: 900 } });
const page = await context.newPage();
page.on("console", (m) => ["error", "warning"].includes(m.type()) && seen.console.push(`${m.type()}: ${m.text()}`));
page.on("pageerror", (e) => seen.console.push(`pageerror: ${e.message}`));
page.on("response", (r) => {
  const path = new URL(r.url()).pathname;
  if (r.status() >= 400) seen.failedRequests.push(`${r.status()} ${r.request().method()} ${path}`);
});

async function shot(name) {
  await page.screenshot({ path: join(out, `${name}.png`), fullPage: true });
  seen.shots.push(`${name}.png`);
}
const squeeze = (text) => text.replace(/\s+/g, " ").trim();

/** What a run screen says, read from the page as text (no number is worked out here). */
async function readRun() {
  return page.evaluate(() => {
    const text = (el) => (el?.textContent ?? "").replace(/\s+/g, " ").trim();
    const limits = document.querySelector(".limits");
    const expert = document.querySelector("#expert-title")?.closest("section");
    const firstNumber = expert?.querySelector("table.figures:not(.limits table) tbody td strong[data-exact]");
    const scoreRows = [...(expert?.querySelectorAll(":scope > table.figures tbody tr") ?? [])].map(text);
    return {
      limitsOnScreen: limits !== null,
      // 4 = DOCUMENT_POSITION_FOLLOWING: the first expert number comes after the limits block.
      limitsBeforeTheScore:
        limits && firstNumber ? Boolean(limits.compareDocumentPosition(firstNumber) & 4) : null,
      expertRows: scoreRows,
      wordsInsteadOfNumbers: [...document.querySelectorAll(".words")].map(text),
      provisionalMarks: [...document.querySelectorAll(".badge.kind-provisional")].length,
      headings: [...document.querySelectorAll("main h2")].map(text),
    };
  });
}

async function openRun(runId, name) {
  await page.goto(`${BASE}/evaluation/runs/${runId}`);
  await page.locator("dl.facts").first().waitFor();
  seen.notes[name] = { runId, ...(await readRun()) };
  await shot(name);
}

try {
  // 1. Sign in as the admin the shell script made.
  await page.goto(`${BASE}/evaluation`);
  await page.getByRole("heading", { name: "Sign in" }).waitFor();
  await page.getByLabel("Email").fill(adminEmail);
  await page.getByLabel("Password").fill(adminPassword);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Evaluation" }).waitFor();

  // 2. The list of runs, reached through the navigation.
  await page.getByRole("link", { name: "Evaluation" }).click();
  await page.getByRole("heading", { name: "Evaluation", level: 1 }).waitFor();
  await page.locator("table.figures").first().waitFor();
  seen.notes.list = {
    status: squeeze(await page.getByRole("status").first().innerText()),
    datasets: await page.locator("section.card h2").allInnerTexts(),
    rows: await page.locator("table.figures tbody tr").count(),
  };
  await shot("01-runs");

  // 3. One run of each kind.
  if (runs.expert) await openRun(runs.expert, "02-run-expert-score-with-limits");
  if (runs.withheld) await openRun(runs.withheld, "03-run-expert-score-withheld");
  if (runs.papers) await openRun(runs.papers, "04-run-awaiting-expert-labels");
  if (runs.no_checker) await openRun(runs.no_checker, "05-run-system-without-a-checker");
  if (runs.recorded_b) await openRun(runs.recorded_b, "06-run-recorded");

  // 4. Two recorded runs, chosen with the checkboxes like a person would.
  if (runs.recorded_a && runs.recorded_b) {
    await page.goto(`${BASE}/evaluation`);
    await page.locator("table.figures").first().waitFor();
    await page.getByLabel(`Choose run ${runs.recorded_a} for the comparison`).check();
    await page.getByLabel(`Choose run ${runs.recorded_b} for the comparison`).check();
    await page.getByRole("button", { name: "Compare the two chosen runs" }).click();
    await page.getByRole("heading", { name: "The figures, side by side" }).waitFor();
    seen.notes.compareRecorded = {
      address: new URL(page.url()).pathname + new URL(page.url()).search,
      rows: (await page.locator("section.card").last().locator("tbody tr").allInnerTexts()).map(squeeze),
    };
    await shot("07-compare-two-recorded-runs");
  }

  // 5. Two reproducible runs with an expert score: both sets of limits must be on the screen.
  if (runs.rep_a && runs.rep_b) {
    await page.goto(`${BASE}/evaluation/compare?a=${runs.rep_a}&b=${runs.rep_b}`);
    await page.getByRole("heading", { name: "The figures, side by side" }).waitFor();
    seen.notes.compareReproducible = {
      limitsBlocks: await page.locator(".limits").count(),
      rows: (await page.locator("section.card").last().locator("tbody tr").allInnerTexts()).map(squeeze),
    };
    await shot("08-compare-two-checker-versions");
  }

  // 6. A run with limits against the same run without: the side without shows words.
  if (runs.withheld && runs.expert) {
    await page.goto(`${BASE}/evaluation/compare?a=${runs.expert}&b=${runs.withheld}`);
    await page.getByRole("heading", { name: "The figures, side by side" }).waitFor();
    seen.notes.compareWithheld = {
      limitsBlocks: await page.locator(".limits").count(),
      firstRow: squeeze(await page.locator("section.card").last().locator("tbody tr").first().innerText()),
    };
    await shot("09-compare-one-side-withheld");
  }

  // 7. An id that is not registered: the error state.
  await page.goto(`${BASE}/evaluation/runs/rep-20000101T000000Z-000000`);
  await page.getByRole("alert").waitFor();
  seen.notes.unknownRun = squeeze(await page.getByRole("alert").innerText());
  await shot("10-unknown-run");

  // 8. An ordinary user: no link, and the screen says who it is for.
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByRole("heading", { name: "Sign in" }).waitFor();
  await page.getByRole("link", { name: "Create one" }).click();
  await page.getByRole("heading", { name: "Create an account" }).waitFor();
  await page.getByLabel("Email").fill(`tour-${randomBytes(4).toString("hex")}@example.org`);
  await page.getByLabel("Password").fill(randomBytes(12).toString("hex"));
  await page.keyboard.press("Enter");
  await page.getByRole("heading", { name: "Documents" }).waitFor();
  seen.notes.userSeesEvaluationLink = (await page.getByRole("link", { name: "Evaluation" }).count()) > 0;
  await page.goto(`${BASE}/evaluation`);
  await page.getByText("The evaluation pages are for administrators.").waitFor();
  // And the service itself, asked directly with that user's session, refuses.
  seen.notes.userAskedTheService = await page.evaluate(async () => {
    const refreshed = await fetch("/v1/auth/refresh", { method: "POST", credentials: "include" });
    const token = (await refreshed.json()).access_token;
    const answer = await fetch("/v1/admin/eval/runs", { headers: { Authorization: `Bearer ${token}` } });
    return { status: answer.status, code: (await answer.json()).error?.code };
  });
  await shot("11-not-an-admin");
  seen.ok = true;
} catch (error) {
  seen.ok = false;
  seen.error = String(error);
  await shot("99-where-it-stopped").catch(() => undefined);
} finally {
  writeFileSync(join(out, "dashboard.json"), `${JSON.stringify(seen, null, 2)}\n`);
  await browser.close();
}
console.log(JSON.stringify({ ok: seen.ok, shots: seen.shots.length, error: seen.error }, null, 2));
process.exit(seen.ok ? 0 : 1);
