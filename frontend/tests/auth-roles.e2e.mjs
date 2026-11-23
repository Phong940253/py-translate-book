// What a reader sees, and what the reader and the owner are told they are.
//
// The role comes from GET /api/auth/me: a LAN request is the owner without any
// password, an outside request with no session is a reader. The server refuses
// writes either way; this checks the UI does not hand a reader the controls.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const OWNER = { user: null, role: "owner", lan: true, configured: false };
const READER = { user: null, role: "reader", lan: false, configured: true };

async function open(browser, t, session) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.route("**/api/auth/me", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(session) }),
  );
  for (const path of ["bootstrap", "library/items", "library", "library/continue", "jobs", "statistics"]) {
    await page.route(`**/api/${path}**`, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [], jobs: [], facets: {} }) }),
    );
  }
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  return page;
}

test("the LAN owner gets the controls", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await open(browser, t, OWNER);
  const nav = page.getByRole("navigation", { name: "Điều hướng chính" });
  await nav.waitFor({ timeout: 15000 });
  const labels = (await nav.getByRole("link").allInnerTexts()).join(" | ").toLowerCase();
  assert.equal(/dịch mới|job/.test(labels), true, `the owner lost the job page: ${labels}`);
  assert.equal(/minh hoạ/.test(labels), true, `the owner lost illustrations: ${labels}`);
});

test("a reader is not offered the job queue or the config", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await open(browser, t, READER);
  const nav = page.getByRole("navigation", { name: "Điều hướng chính" });
  await nav.waitFor({ timeout: 15000 });
  const labels = await nav.getByRole("link").allInnerTexts();
  const joined = labels.join(" | ").toLowerCase();
  assert.equal(/job/.test(joined), false, `a reader still sees a job link: ${joined}`);
  assert.equal(/illustration|minh hoạ/i.test(joined), false, `a reader still sees illustrations: ${joined}`);
  assert.equal(/thư viện|library/.test(joined), true, `a reader lost the library: ${joined}`);
});

test("the login page renders outside the LAN", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await open(browser, t, READER);
  await page.goto(`${baseUrl}login`, { waitUntil: "domcontentloaded" });
  await page.getByRole("heading", { name: "Đăng nhập" }).waitFor({ timeout: 15000 });
  assert.equal(await page.locator('input[type="password"]').count(), 1);
});
