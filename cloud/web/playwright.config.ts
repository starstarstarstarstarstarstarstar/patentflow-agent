import { defineConfig } from "@playwright/test";

// End-to-end tests: a real browser against the RUNNING containers (bash deploy/stack.sh up --e2e).
// These tests start nothing themselves. Run them with: bash deploy/e2e/run.sh
//
// The address is 127.0.0.1, never "localhost": the service accepts a refresh and a
// sign-out from the one origin it was told about.
export default defineConfig({
  testDir: "e2e",
  // The tests are one story told in order (sign up, upload, ask, ...), so one at a time.
  workers: 1,
  fullyParallel: false,
  // No second try: a test that passes only sometimes should be seen, not hidden.
  retries: 0,
  timeout: 240_000,
  expect: { timeout: 20_000 },
  reporter: [["list"]],
  outputDir: "test-results/playwright",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:8650",
    viewport: { width: 1280, height: 900 },
    headless: true,
    trace: "retain-on-failure",
    // On this machine the browser Playwright downloaded earlier may sit at another path.
    launchOptions: { executablePath: process.env.E2E_CHROME || undefined },
  },
});
