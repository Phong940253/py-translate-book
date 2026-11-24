// The English locale must come from the components themselves.
//
// Regression: English used to be produced by `RouteTranslation`, a
// MutationObserver on `document.body` that rewrote text nodes after every
// render. It fought React for the same nodes (a re-render restored Vietnamese)
// and every string rendered later was missed. `t()` in `lib/i18n.ts` replaced
// it, so these assertions check the strings React actually renders, not ones a
// second pass patched in behind its back.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

async function newPage(browser, lang) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  const page = await context.newPage();
  await page.addInitScript((value) => localStorage.setItem("v2.lang", value), lang);
  // No API mocks: these pages only need their own chrome, and every query falls
  // back to its error/empty state when the preview server answers with the
  // index.html shell instead of JSON.
  return { context, page };
}

async function navLabels(page) {
  await page.waitForSelector("aside nav a", { timeout: 20000 });
  return (await page.locator("aside nav a").allInnerTexts()).map((text) => text.trim());
}

test("english nav comes from t(), not from a DOM walker", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { context, page } = await newPage(browser, "en");
  t.after(() => context.close());

  await page.goto(`${baseUrl}jobs/new`);
  const labels = await navLabels(page);
  assert.deepEqual(labels, [
    "Overview",
    "New translation",
    "Library",
    "Illustrations",
    "Background music",
    "Read-aloud voices",
    "Reading stats",
    "API keys",
    "Translation settings",
    "Advanced YAML",
    "Appearance",
  ]);
});

test("vietnamese stays vietnamese", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { context, page } = await newPage(browser, "vi");
  t.after(() => context.close());

  await page.goto(`${baseUrl}jobs/new`);
  const labels = await navLabels(page);
  assert.deepEqual(labels.slice(0, 3), ["Tổng quan", "Dịch mới", "Thư viện"]);
});

test("page body strings follow the locale too", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());

  const english = await newPage(browser, "en");
  t.after(() => english.context.close());
  await english.page.goto(`${baseUrl}jobs/new`);
  await english.page.waitForSelector("form", { timeout: 20000 });
  const englishText = await english.page.locator("form").innerText();
  assert.ok(englishText.includes("Start translation"), englishText.slice(0, 200));
  assert.ok(!englishText.includes("Bắt đầu dịch"), englishText.slice(0, 200));

  const vietnamese = await newPage(browser, "vi");
  t.after(() => vietnamese.context.close());
  await vietnamese.page.goto(`${baseUrl}jobs/new`);
  await vietnamese.page.waitForSelector("form", { timeout: 20000 });
  const vietnameseText = await vietnamese.page.locator("form").innerText();
  assert.ok(vietnameseText.includes("Bắt đầu dịch"), vietnameseText.slice(0, 200));
});
