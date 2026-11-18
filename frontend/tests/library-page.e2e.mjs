// The library is now server-driven: filters, search and paging live in the URL
// and the list comes from /api/library/items. These tests pin the parts a user
// touches — filter → URL, card → chapter drawer, select → collection — against
// mocked API responses (the preview shell has no Flask behind it).
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const entry = (name, status, extra = {}) => ({
  name,
  path: `F:/books/${name}`,
  size_mb: 1.5,
  kind: status === "done" ? "translated" : "source",
  status,
  label: status,
  progress: null,
  chapters: 12,
  created_at: 1700000000,
  modified_at: 1700000100,
  meta: { title: name, author: "Ai đó", language: "zh" },
  ...extra,
});

const card = (id, title, rank) => ({
  book_id: id,
  base_name: title,
  title,
  rank,
  source: entry(`${title}.epub`, "untranslated"),
  translations: rank === "done" ? [entry(`${title}-dich.epub`, "done")] : [],
  entries: rank === "done"
    ? [entry(`${title}.epub`, "untranslated"), entry(`${title}-dich.epub`, "done")]
    : [entry(`${title}.epub`, "untranslated")],
  preferred: rank === "done" ? entry(`${title}-dich.epub`, "done") : entry(`${title}.epub`, "untranslated"),
  audio: { chapters: rank === "done" ? 3 : 0, bytes: 1024 },
  read: null,
  duplicate: false,
});

const readCard = (() => {
  const base = card("c3", "Gamma", "done");
  // Both files have their own position: the source was read to chapter 7, the
  // translation to chapter 40. The card-wide `read` is only the newest of the
  // two, and the version <select> must decide which one "Đọc tiếp" follows.
  const src = { ...base.source, read: { chapter: 7, pct: 58, at: 1700000500 } };
  const translated = base.entries.find((item) => item.path.endsWith("-dich.epub"));
  const trans = { ...translated, read: { chapter: 40, pct: 90, at: 1700000300 } };
  return {
    ...base,
    source: src,
    translations: [trans],
    entries: [src, trans],
    read: { chapter: 7, pct: 58, at: 1700000500, path: "F:/books/Gamma.epub" },
  };
})();

const ALL = [card("a1", "Alpha", "untranslated"), card("b2", "Beta", "done"), readCard];

const facetPayload = (items, status) => ({
  items,
  total: items.length,
  page: 1,
  per_page: 24,
  pages: 1,
  facets: { all: 3, done: 2, partial: 0, assumed: 0, untranslated: 1, audio: 2 },
  stats: { total: 2, done: 1, untranslated: 1 },
  scanning: false,
  indexing: false,
  locale: "vi",
  filtered: status,
});

async function mockApi(page, calls) {
  await page.route("**/api/library/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path.endsWith("/api/library/items")) {
      const status = url.searchParams.get("status") || "";
      const items = status === "done" ? ALL.filter((item) => item.rank === "done")
        : status === "untranslated" ? ALL.filter((item) => item.rank === "untranslated")
        : ALL;
      return route.fulfill({ json: facetPayload(items, status) });
    }
    if (path.endsWith("/api/library/continue")) return route.fulfill({ json: { items: [] } });
    if (path.endsWith("/api/library/collections")) {
      return route.fulfill({ json: { collections: [{ id: 7, name: "Đang đọc", count: 1 }] } });
    }
    if (path.endsWith("/api/library/status")) {
      return route.fulfill({ json: { scanning: false, scanned_at: 1, error: null, stats: { total: 2 } } });
    }
    if (path.includes("/api/library/books/")) {
      return route.fulfill({
        json: {
          book_id: "b2",
          title: "Beta",
          base_name: "Beta",
          rank: "done",
          entries: [entry("Beta-dich.epub", "done")],
          chapters: [
            { n: 1, title: "Mở đầu", chars: 900, audio: { pieces: 3, bytes: 100 } },
            { n: 2, title: "Tiếp", chars: 800, audio: null },
          ],
          audio: { chapters: 1, bytes: 100 },
          read: { chapter: 2, pct: 40, at: 1700000200, path: "F:/books/Beta-dich.epub" },
          jobs: [{ id: "c803063f1234", status: "done", created_at: 1700000000, from_chapter: 1, to_chapter: 2, last_completed: 2, total_chapters: 2, engine: "webai", model: "x", error: null }],
        },
      });
    }
    if (path.includes("/api/library/collections/7/books")) {
      calls.push(route.request().postDataJSON());
      return route.fulfill({ json: { changed: 1, collections: [{ id: 7, name: "Đang đọc", count: 2 }] } });
    }
    return route.fulfill({ json: {} });
  });
  await page.route("**/api/books/cover**", (route) => route.fulfill({ status: 404, body: "" }));
}

test("a filter lives in the URL, so the view can be reloaded and shared", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await mockApi(page, []);

  await page.goto(`${baseUrl}library`);
  await page.getByTestId("library-card").first().waitFor({ timeout: 20000 });
  assert.equal(await page.getByTestId("library-card").count(), 3);

  await page.getByRole("button", { name: /Đã dịch/ }).first().click();
  await page.waitForFunction(() => location.search.includes("status=done"), null, { timeout: 5000 });
  await page.waitForFunction(
    () => document.querySelectorAll('[data-testid="library-card"]').length === 2,
    null,
    { timeout: 5000 },
  );

  // A reload keeps the filter: it is in the URL, not in component state.
  await page.reload();
  await page.getByTestId("library-card").first().waitFor({ timeout: 20000 });
  assert.match(page.url(), /status=done/);
  assert.equal(await page.getByTestId("library-card").count(), 2);
});

test("a card opens the chapter list, not just chapter 1 of the reader", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await mockApi(page, []);

  await page.goto(`${baseUrl}library`);
  const first = page.getByTestId("library-card").first();
  await first.waitFor({ timeout: 20000 });
  await first.getByRole("button", { name: /Xem chi tiết/ }).click();

  const drawer = page.getByTestId("library-drawer");
  await drawer.waitFor({ timeout: 10000 });
  await drawer.getByText("Mở đầu").waitFor({ timeout: 10000 });
  assert.match(await drawer.innerText(), /Đọc tiếp chương 2|Đọc chương này|Chương/);

  const chapterLink = drawer.getByRole("link", { name: "Đọc", exact: true }).nth(1);
  assert.match(await chapterLink.getAttribute("href"), /\/read\?path=.*n=2/);
});

test("selecting cards adds them to a collection in one request", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  const calls = [];
  await mockApi(page, calls);

  await page.goto(`${baseUrl}library`);
  await page.getByTestId("library-card").first().waitFor({ timeout: 20000 });

  await page.getByRole("button", { name: /Chọn nhiều/ }).click();
  const cards = page.getByTestId("library-card");
  await cards.nth(0).getByRole("button", { name: /Xem chi tiết/ }).click();
  await cards.nth(1).getByRole("button", { name: /Xem chi tiết/ }).click();
  await page.getByText(/Đã chọn 2 sách/).waitFor({ timeout: 5000 });

  await page.getByTestId("bulk-collection").selectOption("7");
  await page.waitForFunction(() => document.body.innerText.includes("thêm"), null, { timeout: 5000 });
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].book_ids, ["a1", "b2"]);
  assert.equal(calls[0].add, true);
});

test("continue reading follows the reading position, not the translation", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await mockApi(page, []);

  await page.goto(`${baseUrl}library`);
  await page.getByTestId("library-card").first().waitFor({ timeout: 20000 });

  const gamma = page.getByTestId("library-card").filter({ hasText: "Gamma" }).first();
  const read = gamma.getByRole("link", { name: /Đọc tiếp chương 7/ });
  await read.waitFor({ timeout: 5000 });
  const href = await read.getAttribute("href");
  // The file the position belongs to, at the chapter it stopped in.
  assert.match(href, /Gamma\.epub/);
  assert.match(href, /n=7/);

  // A card without a position keeps the plain "read" label.
  const alpha = page.getByTestId("library-card").filter({ hasText: "Alpha" }).first();
  assert.equal(await alpha.getByRole("link", { name: /Đọc tiếp/ }).count(), 0);
});

test("the version picker decides which file and chapter the card resumes", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await mockApi(page, []);

  await page.goto(`${baseUrl}library`);
  await page.getByTestId("library-card").first().waitFor({ timeout: 20000 });
  const gamma = page.getByTestId("library-card").filter({ hasText: "Gamma" }).first();

  // Default: the file the reader stopped in last (source, chapter 7).
  await gamma.getByRole("link", { name: /Đọc tiếp chương 7/ }).waitFor({ timeout: 5000 });

  // Pick the finished translation: label, href and the "đọc tới" line must all
  // switch to *its* position (chapter 40), not keep the source's chapter 7.
  await gamma.locator("select").selectOption("F:/books/Gamma-dich.epub");
  const link = gamma.getByRole("link", { name: /Đọc tiếp chương 40/ });
  await link.waitFor({ timeout: 5000 });
  const href = await link.getAttribute("href");
  assert.match(href, /Gamma-dich\.epub/);
  assert.match(href, /n=40/);
  assert.match(await gamma.innerText(), /Đọc tới chương 40/);
  assert.doesNotMatch(await gamma.innerText(), /Đọc tới chương 7/);

  // Back to the source: chapter 7 again.
  await gamma.locator("select").selectOption("F:/books/Gamma.epub");
  await gamma.getByRole("link", { name: /Đọc tiếp chương 7/ }).waitFor({ timeout: 5000 });
});
