// A running job must be visible from every page, and the tab title must carry
// its percentage.
//
// Before this, only the dashboard and the job page knew a job was running: from
// /library or /music the app looked idle, so starting a second translation of
// the same book felt safe. The header pill (and the title) read the shared
// `["jobs"]` query, so these assertions use a mocked list.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const runningJob = {
  id: "abc123",
  created_at: 1,
  status: "running",
  params: { input: "F:\\books\\A.epub", output: "F:\\books\\A.epub.translated.epub" },
  progress: { total_chapters: 100, last_completed: 42, last_completed_chapter: 42 },
  result: null,
  error: null,
  stop_requested: false,
};

async function openLibrary(browser, t, jobs) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.route("**/api/jobs", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ jobs }) }),
  );
  await page.route("**/api/library**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ groups: [], stats: {}, locale: "vi" }) }),
  );
  await page.goto(`${baseUrl}library`);
  return page;
}

test("the header pill shows a running job from any page", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openLibrary(browser, t, [runningJob]);

  const pill = page.getByTestId("job-pill");
  await pill.waitFor({ timeout: 20000 });
  const text = (await pill.innerText()).replace(/\s+/g, " ").trim();
  assert.match(text, /A/, text);
  assert.match(text, /42%/, text);

  const href = await pill.locator("a").getAttribute("href");
  assert.equal(href, "/jobs/abc123");

  const title = await page.title();
  assert.ok(title.startsWith("42%"), title);
  assert.match(title, /A/, title);
});

test("no running job leaves the header empty and the title alone", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openLibrary(browser, t, [{ ...runningJob, status: "done", progress: { total_chapters: 100, last_completed: 100 } }]);

  await page.waitForSelector("h1", { timeout: 20000 });
  await page.waitForTimeout(600);
  assert.equal(await page.getByTestId("job-pill").count(), 0);
  const title = await page.title();
  assert.ok(!title.includes("%"), title);
});
