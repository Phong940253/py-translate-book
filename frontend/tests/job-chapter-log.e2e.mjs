// Chapter logs are per chapter, because the job log is capped to its newest
// lines: on a 670-chapter book the log for chapter 371 is gone by the time
// anyone asks why that chapter was retried. The chapter table now opens the
// chapter's own log inline; this test pins both answers — a chapter with a log
// shows it, a chapter without one says so instead of looking broken.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const job = {
  id: "chap371",
  created_at: 1700000000,
  status: "done",
  params: {
    input: "F:/books/A.epub",
    output: "F:/books/A-dich.epub",
    from_chapter: 1,
    to_chapter: 2,
  },
  progress: { total_chapters: 2, last_completed: 2, done: true },
  result: null,
  error: null,
  stop_requested: false,
};

const chapters = {
  job: job.id,
  status: "done",
  total: 2,
  from_chapter: 1,
  to_chapter: 2,
  last_completed: 2,
  voice: null,
  book: "A-dich.epub",
  error: null,
  chapters: [
    { n: 1, title: "Chương một", chars: 1200, translated: true, has_log: true, audio_pieces: 0, audio_bytes: 0 },
    { n: 2, title: "Chương hai", chars: 900, translated: true, has_log: false, audio_pieces: 0, audio_bytes: 0 },
  ],
};

const LOG_TEXT = [
  "--- chapter 1: Chương một ---",
  "2026-11-19 05:11:33,973 | WARNING | Untranslated Chinese remains | source_cjk=78 | output_cjk=78",
  "2026-11-19 05:11:33,980 | WARNING | Segment is still 22% Chinese (19/88 chars) — retrying",
].join("\n");

async function openJobPage(browser, t) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.route("**/api/jobs/chap371", (route) => route.fulfill({ json: { job } }));
  await page.route("**/api/jobs/chap371/chapters", (route) => route.fulfill({ json: chapters }));
  await page.route("**/api/jobs/chap371/chapters/*/log", (route) => {
    const n = Number(route.request().url().split("/chapters/")[1].split("/")[0]);
    route.fulfill({
      json: n === 1
        ? { job: job.id, chapter: 1, present: true, lines: 3, text: LOG_TEXT }
        : { job: job.id, chapter: n, present: false, lines: 0, text: "" },
    });
  });
  // The SSE stream never settles under `page.route`, so it is answered once and
  // closed: the page falls back to polling the (mocked) job record.
  await page.route("**/api/jobs/chap371/stream", (route) =>
    route.fulfill({ status: 200, contentType: "text/event-stream", body: "event: hello\ndata: {}\n\n" }),
  );
  await page.route("**/api/tts/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/jobs", (route) => route.fulfill({ json: { jobs: [job] } }));
  await page.goto(`${baseUrl}jobs/chap371`, { waitUntil: "domcontentloaded" });
  return page;
}

test("a chapter with a log shows it inline", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openJobPage(browser, t);

  const row = page.getByRole("row", { name: /Chương một/ });
  await row.waitFor({ timeout: 20000 });
  await row.getByRole("button", { name: /Xem log của chương này/ }).click();

  // Both the card list and the table are in the DOM (one is hidden by CSS), so
  // the assertions are scoped to the table to avoid reading the hidden copy.
  const pre = page.locator("table pre");
  await pre.waitFor({ timeout: 5000 });
  const text = await pre.innerText();
  assert.match(text, /Untranslated Chinese remains/, text);
  assert.match(text, /Segment is still 22% Chinese/, text);

  // Clicking again closes it: the panel is a toggle, not an ever-growing list.
  await row.getByRole("button", { name: /Xem log của chương này/ }).click();
  await page.waitForFunction(
    () => document.querySelectorAll("table pre").length === 0,
    null,
    { timeout: 5000 },
  );
});

test("a chapter without a log says so instead of failing", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openJobPage(browser, t);

  const row = page.getByRole("row", { name: /Chương hai/ });
  await row.waitFor({ timeout: 20000 });
  await row.getByRole("button", { name: /Xem log của chương này/ }).click();

  // The note lives in the expanded <tr> below the chapter row, not in it.
  const note = page.locator("table").getByText(/không có log riêng/).first();
  await note.waitFor({ timeout: 5000 });
  assert.equal(await page.locator("table pre").count(), 0, "no log panel for a chapter with no log");
});
