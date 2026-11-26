// One story, in order, through the real page against the real containers:
// sign up, sign out, sign in, upload, wait for the worker, open the document, ask, open the
// evidence inspector, a second user who must not see the first user's document, the admin
// made at start-up, sign out.
//
// The "model" behind the worker in this set-up is a fixed script (deploy/e2e/model.Dockerfile),
// so these tests show that the PARTS ARE CONNECTED. They say nothing about the quality of
// an answer.
import { randomBytes } from "node:crypto";
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";

const here = dirname(fileURLToPath(import.meta.url));
const PDF = join(here, "fixtures", "sample.pdf");
const SHOTS = process.env.E2E_SHOTS ?? join(here, "..", "test-results", "shots");
mkdirSync(SHOTS, { recursive: true });

// A new address on every run, so a second run against the same database still starts clean.
const person = (name: string) => ({
  email: `${name}-${randomBytes(4).toString("hex")}@example.org`,
  password: randomBytes(12).toString("hex"), // never printed
});
const first = person("first");
const second = person("second");

test.describe.configure({ mode: "serial" });

let context: BrowserContext;
let page: Page;
let documentPath = ""; // /documents/<id> of the first user's document
// What the browser's console complained about. A blocked script or style (the content
// policy) would show up here.
const complaints: string[] = [];

function listen(to: Page) {
  to.on("pageerror", (error) => complaints.push(`pageerror: ${error.message}`));
  to.on("console", (message) => {
    // The browser logs every 4xx reply as an "error". Those are expected here (a visitor
    // has no session yet; the second user is refused), so they are not complaints.
    if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) {
      complaints.push(message.text());
    }
  });
}
const shot = (of: Page, name: string) => of.screenshot({ path: join(SHOTS, `${name}.png`), fullPage: true });

async function signUp(on: Page, who: { email: string; password: string }) {
  await on.goto("/");
  await on.getByRole("link", { name: "Create one" }).click();
  await expect(on.getByRole("heading", { name: "Create an account" })).toBeVisible();
  await on.getByLabel("Email").fill(who.email);
  await on.getByLabel("Password").fill(who.password);
  await on.keyboard.press("Enter");
  await expect(on.getByRole("heading", { name: "Documents" })).toBeVisible();
}

async function signIn(on: Page, who: { email: string; password: string }) {
  await expect(on.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await on.getByLabel("Email").fill(who.email);
  await on.getByLabel("Password").fill(who.password);
  await on.getByRole("button", { name: "Sign in" }).click();
}

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext();
  page = await context.newPage();
  listen(page);
});
test.afterAll(async () => {
  await context?.close();
});

test("a visitor gets the sign-in screen, and the page comes with its content policy", async () => {
  const reply = await page.goto("/documents");
  expect(reply?.status()).toBe(200);
  const policy = reply?.headers()["content-security-policy"] ?? "";
  expect(policy).toContain("default-src 'self'");
  expect(policy).toContain("frame-ancestors 'none'");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await shot(page, "01-sign-in");
});

test("sign up", async () => {
  await signUp(page, first);
  await expect(page.getByText("You have no documents yet.")).toBeVisible();
  await shot(page, "02-signed-up-no-documents");
});

test("sign out, then sign in again", async () => {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  // A wrong password is refused and says so.
  await signIn(page, { email: first.email, password: "not the password at all" });
  await expect(page.getByRole("alert")).toBeVisible();
  await shot(page, "03-sign-in-refused");
  await signIn(page, first);
  await expect(page.getByRole("heading", { name: "Documents" })).toBeVisible();
});

test("upload a PDF and wait for the worker to read it", async () => {
  await page.getByLabel(/Add a document/).setInputFiles(PDF);
  await page.getByRole("button", { name: "Upload" }).click();
  // The row turns to "done" only after the worker container took the job from the queue,
  // parsed the file, made the vectors and saved them.
  await expect(page.locator(".badge.status-done")).toBeVisible({ timeout: 180_000 });
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await shot(page, "04-document-done");
});

test("open the document and see its passages", async () => {
  await page.locator("tbody tr th a").first().click();
  await expect(page.locator(".passage").first()).toBeVisible();
  // A sentence of the uploaded file, as the parser in the worker read it.
  await expect(page.getByText(/cured at 180 degrees Celsius for 45 minutes/).first()).toBeVisible();
  documentPath = new URL(page.url()).pathname;
  expect(documentPath).toMatch(/^\/documents\/.+/);
  await shot(page, "05-document-view");
});

test("ask a question and open the evidence inspector", async () => {
  await page.getByRole("link", { name: "Ask", exact: true }).click();
  await page.getByLabel("Your question").fill("How was the coating cured?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("heading", { name: /^Claims in the answer/ })).toBeVisible({ timeout: 120_000 });
  // The scripted stand-in always plants claims the checker must throw out. They have to
  // be SHOWN as withheld, not dropped silently and not shown as part of the answer.
  await expect(page.getByRole("heading", { name: /^Withheld by the checker/ })).toBeVisible();
  await shot(page, "06-answer");

  // A kept claim: the inspector marks the quoted words inside the passage they came from.
  await page.locator("button.claim:not(.withheld)").first().click();
  const mark = page.locator(".inspector mark").first();
  await expect(mark).toBeVisible();
  expect(((await mark.innerText()) ?? "").trim().length).toBeGreaterThan(10);
  await shot(page, "07-evidence-kept");
  await page.keyboard.press("Escape");
  await expect(page.locator(".inspector")).toHaveCount(0);

  // A withheld claim: the inspector says which check failed.
  const withheld = page.locator("button.claim.withheld");
  expect(await withheld.count()).toBeGreaterThan(0);
  await withheld.first().click();
  await expect(page.locator(".inspector .check-fail").first()).toBeVisible();
  await shot(page, "08-evidence-withheld");
  await page.keyboard.press("Escape");
});

test("a second user cannot see the first user's document", async ({ browser }) => {
  const other = await browser.newContext(); // its own cookies: a different person
  const theirs = await other.newPage();
  listen(theirs);
  await signUp(theirs, second);
  // Their list is empty: the first user's document is not in it.
  await expect(theirs.getByText("You have no documents yet.")).toBeVisible();
  await expect(theirs.locator("tbody tr")).toHaveCount(0);
  // Typing the first user's address: the service answers 404, the same as for a document
  // that does not exist, and no passage is shown.
  const id = documentPath.split("/").pop() ?? "";
  const refused = theirs.waitForResponse((r) => r.url().includes(`/v1/documents/${id}`));
  await theirs.goto(documentPath);
  expect((await refused).status()).toBe(404);
  // The page says the same thing it says for an id that never existed.
  await expect(theirs.getByText("You have no document with this id.")).toBeVisible();
  await expect(theirs.locator(".passage")).toHaveCount(0);
  await expect(theirs.getByText(/cured at 180 degrees/)).toHaveCount(0);
  await shot(theirs, "09-second-user-refused");
  await other.close();
});

test("the admin made at start-up can sign in and sees the admin screens", async ({ browser }) => {
  const email = process.env.E2E_ADMIN_EMAIL;
  const password = process.env.E2E_ADMIN_PASSWORD;
  test.skip(!email || !password, "E2E_ADMIN_EMAIL and E2E_ADMIN_PASSWORD are not set (deploy/e2e/run.sh sets them)");
  const admins = await browser.newContext();
  const theirs = await admins.newPage();
  listen(theirs);
  await theirs.goto("/");
  await signIn(theirs, { email: email ?? "", password: password ?? "" });
  await expect(theirs.getByRole("heading", { name: "Documents" })).toBeVisible();
  await expect(theirs.getByRole("link", { name: "Cost and latency" })).toBeVisible();
  await theirs.getByRole("link", { name: "Cost and latency" }).click();
  await expect(theirs.locator("main")).toContainText(/API charges|usage/i);
  await shot(theirs, "10-admin-cost-and-latency");
  await admins.close();
});

test("an ordinary user has no admin links", async () => {
  await expect(page.getByRole("link", { name: "Cost and latency" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Evaluation" })).toHaveCount(0);
});

test("sign out ends the session", async () => {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  // Loading the page again asks the service for a new session with the cookie. There is
  // none any more, so the sign-in screen stays.
  await page.goto("/documents");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Documents" })).toHaveCount(0);
  await shot(page, "11-signed-out");
});

test("the browser's console had no complaint (the content policy blocked nothing)", async () => {
  expect(complaints).toEqual([]);
});
