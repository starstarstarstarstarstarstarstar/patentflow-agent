// Drive the real page in a real (headless) browser and take a picture of every screen.
//
//   node scripts/tour.mjs OUT_FOLDER PDF_PATH
//
// Started by benchmarks/cloud/web_tour.sh, which runs the service, a worker, a model and
// this front end first. It signs up, uploads the PDF, waits for the worker, opens the
// document, asks a question, opens the evidence of a kept and of a withheld claim, checks
// that all of that can be reached with the keyboard alone, and writes what it saw to
// OUT_FOLDER/tour.json. The pictures are for a person (or an AI) to LOOK at; this script
// does not judge them.
import { randomBytes } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright-core";

const [out, pdf] = process.argv.slice(2);
if (!out || !pdf) {
  console.error("usage: node scripts/tour.mjs OUT_FOLDER PDF_PATH");
  process.exit(2);
}
const BASE = process.env.TOUR_BASE ?? "http://127.0.0.1:8650";
const CHROME =
  process.env.TOUR_CHROME ?? join(homedir(), ".cache/ms-playwright/chromium-1243/chrome-linux64/chrome");
mkdirSync(out, { recursive: true });

const seen = { shots: [], notes: {}, console: [], failedRequests: [] };
const email = `tour-${randomBytes(4).toString("hex")}@example.org`;
const password = randomBytes(12).toString("hex"); // never printed, never written down

const browser = await chromium.launch({ executablePath: CHROME, headless: true });
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
const page = await context.newPage();
page.on("console", (m) => ["error", "warning"].includes(m.type()) && seen.console.push(`${m.type()}: ${m.text()}`));
page.on("pageerror", (e) => seen.console.push(`pageerror: ${e.message}`));
page.on("response", (r) => {
  const path = new URL(r.url()).pathname;
  if (r.status() >= 400) seen.failedRequests.push(`${r.status()} ${r.request().method()} ${path}`);
});

async function shot(name, options = {}) {
  const file = join(out, `${name}.png`);
  await page.screenshot({ path: file, fullPage: options.fullPage ?? false });
  seen.shots.push(`${name}.png`);
}
const focused = () =>
  page.evaluate(() => {
    const el = document.activeElement;
    if (!el) return "(nothing)";
    const text = (el.getAttribute("aria-label") ?? el.textContent ?? "").trim().replace(/\s+/g, " ");
    return `${el.tagName.toLowerCase()}${el.id ? `#${el.id}` : ""}: ${text.slice(0, 60)}`;
  });

try {
  // 1. Not signed in: any address leads to the sign-in screen.
  await page.goto(`${BASE}/`);
  await page.getByRole("heading", { name: "Sign in" }).waitFor();
  seen.notes.redirectedTo = new URL(page.url()).pathname;
  await shot("01-sign-in");

  // 2. A wrong password: the error state of the form.
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("not the password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("alert").waitFor();
  seen.notes.signInError = (await page.getByRole("alert").innerText()).replace(/\s+/g, " ");
  await shot("02-sign-in-refused");

  // 3. Create the account, with the keyboard only.
  await page.getByRole("link", { name: "Create one" }).click();
  await page.getByRole("heading", { name: "Create an account" }).waitFor();
  await page.getByLabel("Email").focus();
  await page.keyboard.type(email);
  await page.keyboard.press("Tab");
  await page.keyboard.type(password);
  await shot("03-sign-up");
  await page.keyboard.press("Enter");
  await page.getByRole("heading", { name: "Documents" }).waitFor();
  await page.getByText("You have no documents yet.").waitFor();
  await shot("04-documents-empty");

  // 4. Upload, slowed down so the progress bar can be seen at all on one machine.
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: 400 * 1024,
  });
  await page.getByLabel(/Add a document/).setInputFiles(pdf);
  await page.getByRole("button", { name: "Upload" }).click();
  await page.locator("progress").waitFor();
  await page.waitForFunction(() => (document.querySelector("progress")?.value ?? 0) > 0.2, null, { timeout: 60000 });
  seen.notes.progressSeen = await page.locator(".progress").innerText();
  await shot("05-upload-progress");
  await page.getByText(/arrived\. It is being read now/).waitFor({ timeout: 120000 });
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: -1,
  });
  seen.notes.statusAfterUpload = (await page.locator("tbody tr td").nth(0).innerText()).replace(/\s+/g, " ");
  await shot("06-documents-reading");
  await page.locator(".badge.status-done").waitFor({ timeout: 180000 });
  seen.notes.documentRow = (await page.locator("tbody tr").first().innerText()).replace(/\s+/g, " ");
  await shot("07-documents-done");

  // 5. The same file again: the service says it is a duplicate, and the page says so.
  await page.getByLabel(/Add a document/).setInputFiles(pdf);
  await page.getByRole("button", { name: "Upload" }).click();
  await page.getByText(/You already have this exact file/).waitFor({ timeout: 60000 });
  seen.notes.rowsAfterDuplicate = await page.locator("tbody tr").count();

  // 6. The document view.
  await page.locator("tbody tr th a").first().click();
  await page.locator(".passage").first().waitFor();
  seen.notes.passagesShown = await page.locator(".passage").count();
  seen.notes.passagesLine = await page.getByText(/^Showing \d+ of \d+ passages/).innerText();
  await shot("08-document-view");

  // 7. Ask.
  await page.getByRole("link", { name: "Ask", exact: true }).click();
  await page.getByLabel("Your question").waitFor();
  await page.getByLabel("Your question").fill("What does the paper propose?");
  await shot("09-ask");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await page.getByRole("heading", { name: /^Claims in the answer/ }).waitFor({ timeout: 120000 });
  seen.notes.keptHeading = await page.getByRole("heading", { name: /^Claims in the answer/ }).innerText();
  seen.notes.withheldHeading = await page.getByRole("heading", { name: /^Withheld by the checker/ }).innerText();
  await shot("10-answer", { fullPage: true });

  // 8. The evidence inspector, opened with the keyboard: Tab until a claim has the focus.
  await page.locator("main").focus();
  const path = [];
  for (let i = 0; i < 30; i += 1) {
    await page.keyboard.press("Tab");
    const now = await focused();
    path.push(now);
    if (await page.evaluate(() => document.activeElement?.classList.contains("claim"))) break;
  }
  seen.notes.tabPathToFirstClaim = path;
  await page.keyboard.press("Enter");
  await page.locator(".inspector mark").first().waitFor();
  seen.notes.focusAfterOpen = await focused();
  seen.notes.markedText = await page.locator(".inspector mark").first().innerText();
  seen.notes.pageLabel = await page.locator(".inspector .quote-card strong").first().innerText();
  seen.notes.checks = await page.locator(".inspector .checks li").allInnerTexts();
  await shot("11-evidence-kept", { fullPage: true });
  await page.keyboard.press("Tab");
  seen.notes.focusAfterTab = await focused();
  await page.keyboard.press("Escape");
  seen.notes.focusAfterEscape = await focused();
  seen.notes.inspectorClosedByEscape = (await page.locator(".inspector").count()) === 0;

  // 9. Each withheld claim.
  const withheld = page.locator("button.claim.withheld");
  seen.notes.withheldCount = await withheld.count();
  for (let i = 0; i < (await withheld.count()); i += 1) {
    await withheld.nth(i).click();
    await page.locator(".inspector").waitFor();
    await page.locator(".inspector").evaluate((el) => el.scrollTo(0, 0));
    seen.notes[`withheld${i + 1}`] = {
      badges: await page.locator(".inspector > p .badge").allInnerTexts(),
      warnings: await page.locator(".inspector .warn").allInnerTexts(),
      marks: await page.locator(".inspector mark").count(),
      failedChecks: await page.locator(".inspector .check-fail").allInnerTexts(),
    };
    await shot(`12-evidence-withheld-${i + 1}`, { fullPage: true });
  }

  // 10. A question the (scripted) model declines.
  await page.goto(`${BASE}/ask`);
  await page.getByLabel("Your question").fill("Please abstain from this one.");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await page.getByText("No answer was given.").waitFor({ timeout: 120000 });
  await shot("13-answer-abstained");

  // 11. The list of earlier questions, after a page reload: the session must survive it.
  await page.goto(`${BASE}/ask`);
  await page.getByRole("heading", { name: "Earlier questions" }).waitFor();
  await page.locator("ul.plain li").first().waitFor();
  seen.notes.signedInAfterReload = (await page.getByRole("button", { name: "Sign out" }).count()) === 1;
  seen.notes.earlierQuestions = await page.locator("ul.plain li").count();
  await shot("14-ask-with-history");

  // 12. The service stops answering: the error state, with a way to try again.
  await page.route("**/v1/documents*", (route) => route.abort());
  await page.getByRole("link", { name: "Documents" }).click();
  await page.getByRole("alert").waitFor();
  await shot("15-documents-error");
  await page.unroute("**/v1/documents*");
  await page.getByRole("button", { name: "Try again" }).click();
  await page.locator("tbody tr").first().waitFor();

  // 13. An address that is nobody's document: the same "not found" a stranger would get.
  await page.goto(`${BASE}/documents/${"0".repeat(32)}`);
  await page.getByText("You have no document with this id.").waitFor();
  await shot("16-document-not-found");

  // 14. Delete, in two steps, then sign out.
  await page.goto(`${BASE}/`);
  await page.getByRole("button", { name: /^Delete/ }).click();
  await shot("17-delete-confirm");
  await page.getByRole("button", { name: "Yes, delete" }).click();
  await page.getByText("You have no documents yet.").waitFor();
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByRole("heading", { name: "Sign in" }).waitFor();
  await page.reload();
  await page.getByRole("heading", { name: "Sign in" }).waitFor();
  seen.notes.signedOutAfterReload = true;

  // What the page kept where a script could read it. The token must not be there.
  seen.notes.storage = await page.evaluate(() => ({
    localStorage: Object.keys(localStorage),
    sessionStorage: Object.keys(sessionStorage),
    readableCookies: document.cookie,
  }));
  seen.ok = true;
} catch (error) {
  seen.ok = false;
  seen.error = String(error);
  await shot("99-where-it-stopped", { fullPage: true }).catch(() => undefined);
} finally {
  writeFileSync(join(out, "tour.json"), `${JSON.stringify(seen, null, 2)}\n`);
  await browser.close();
}
console.log(JSON.stringify(seen, null, 2));
process.exit(seen.ok ? 0 : 1);
