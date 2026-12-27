// What the reader page does with a place it was asked to open: a search hit in
// another chapter, a saved paragraph, a page turned a second before leaving.
// Each of these lost its target to the empty document the iframe loads first.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";
const TOTAL = 6;
const PARAGRAPHS = 120;
const text = (ch, n) => `Đoạn ${n} của chương ${ch}${n === 80 ? " có thanh kiếm cổ" : ""}.`;

async function openReader(browser, t, { chapter, state = {}, settings = {} }) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  const puts = [];
  const spoken = [];
  await page.addInitScript((saved) => {
    localStorage.setItem("v2.reader.settings", JSON.stringify(saved));
    window.__media = {};
    if (navigator.mediaSession) {
      navigator.mediaSession.setActionHandler = (name, handler) => { window.__media[name] = handler; };
    }
  }, settings);
  // Catch-all first: Playwright asks the most recently added route first.
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({ json: { title: "Sách thử", total: TOTAL, chapters: [], path: "p.epub" } }));
  await page.route("**/api/reader/doc**", (route) => {
    const ch = Number(new URL(route.request().url()).searchParams.get("n"));
    const body = Array.from({ length: PARAGRAPHS }, (_, n) => `<p>${text(ch, n + 1)}</p>`).join("");
    return route.fulfill({
      contentType: "text/html",
      body: `<html><head><style>body{margin:0;font:16px/1.7 serif}</style></head><body><div class="rd-content">${body}</div></body></html>`,
    });
  });
  await page.route("**/api/reader/chapter**", async (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get("n"));
    // After the document, as a real server often does.
    await new Promise((done) => setTimeout(done, 500));
    return route.fulfill({ json: {
      n, title: `Chương ${n}`, chars: 9000,
      items: Array.from({ length: PARAGRAPHS }, (_, i) => ({ i, type: "p", text: text(n, i + 1) })),
    } });
  });
  await page.route("**/api/reader/state**", (route) => {
    if (route.request().method() !== "PUT") return route.fulfill({ json: { ...state, rev: 1 } });
    puts.push(route.request().postDataJSON().state);
    return route.fulfill({ json: { ok: true } });
  });
  await page.route("**/api/reader/annotations**", (route) => route.fulfill({ json: { anns: [] } }));
  await page.route("**/api/reader/toc**", (route) => route.fulfill({ json: { toc: [], landmarks: [], pages: [] } }));
  await page.route("**/api/reader/search**", (route) => route.fulfill({ json: {
    query: "thanh kiếm", total: 1, truncated: false,
    chapters: [{ n: 3, title: "Chương 3", count: 1, hits: [{ off: 10, snip: "có thanh kiếm cổ" }] }],
  } }));
  await page.route("**/api/tts/voices**", (route) =>
    route.fulfill({ json: { state: "ready", default: "v1", voices: [{ id: "v1", label: "Giọng 1" }] } }));
  // Never answered: the voice stays "loading", which is a live session.
  await page.route("**/api/tts/chapter-audio**", (route) => { spoken.push(route.request().url()); });

  await page.goto(`${baseUrl}read?path=p.epub&n=${chapter}`, { waitUntil: "domcontentloaded" });
  await onChapter(page, chapter);
  return { page, puts, spoken };
}

const onChapter = (page, chapter) => page.waitForFunction(
  (ch) => document.querySelector("iframe")?.contentDocument?.querySelector("p")?.textContent.includes(`chương ${ch}`),
  chapter,
  { timeout: 30000 },
);
/** The first paragraph on screen, 1-based. */
const topParagraph = (page) => page.evaluate(() => {
  const all = [...document.querySelector("iframe").contentDocument.querySelectorAll("p")];
  return all.findIndex((p) => p.getBoundingClientRect().bottom > 0) + 1;
});

test("a search hit in another chapter is marked and scrolled to (M33)", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t, { chapter: 1 });
  await page.getByRole("button", { name: "Tìm trong sách" }).first().click();
  await page.locator('input[type="search"]').fill("thanh kiếm");
  await page.keyboard.press("Enter");
  await page.getByText("có thanh kiếm cổ").first().click();
  await onChapter(page, 3);
  await page.waitForFunction(
    () => document.querySelector("iframe").contentDocument.querySelectorAll(".rd-qhit").length > 0,
    null, { timeout: 10000 },
  );
  await page.waitForTimeout(800);
  const top = await topParagraph(page);
  assert.ok(top > 50 && top <= 80, `the hit is in paragraph 80, the screen starts at ${top}`);
});

test("a silent reader gets the paragraph back without a voice (M32)", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, spoken } = await openReader(browser, t, {
    chapter: 2, state: { pos: { v: 2, ch: 2, item: 59 } },
  });
  await page.waitForTimeout(3000);
  assert.deepEqual(spoken, [], "read-aloud started by itself");
  const top = await topParagraph(page);
  assert.ok(Math.abs(top - 60) <= 1, `paragraph 60 was saved, the screen starts at ${top}`);
});

test("starting to listen in a new book is not mistaken for a restore", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, spoken } = await openReader(browser, t, { chapter: 1 });
  await page.waitForTimeout(1500);
  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.locator('[role="dialog"]').last().getByRole("button", { name: "Đọc chương" }).click();
  await page.waitForTimeout(4000);
  assert.equal(spoken.length, 1, `one press, one session: ${spoken.join(" ")}`);
});

test("next on the last chapter keeps the page (H23)", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t, {
    chapter: TOTAL, state: { pos: { v: 2, ch: TOTAL, item: 1, listening: true } },
  });
  await page.waitForFunction(() => typeof window.__media.nexttrack === "function", null, { timeout: 15000 });
  await page.evaluate(() => window.__media.nexttrack());
  await page.waitForTimeout(1000);
  await onChapter(page, TOTAL);
  await page.evaluate(() => window.__media.previoustrack());
  await onChapter(page, TOTAL - 1);
});

test("leaving right after a scroll still saves the place (M37)", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, puts } = await openReader(browser, t, { chapter: 2, state: { pos: { v: 2, ch: 2, sc: 0.8 } } });
  await page.waitForTimeout(2500);
  for (const put of puts) assert.ok(put.pos.sc > 0.7, `saved ${put.pos.sc} over 0.8 without a scroll`);
  await page.evaluate(() => {
    const doc = document.querySelector("iframe").contentDocument;
    const view = doc.scrollingElement;
    view.scrollTop = (view.scrollHeight - view.clientHeight) * 0.4;
  });
  await page.waitForTimeout(150);
  await page.evaluate(() => { window.history.pushState({}, "", "/music"); window.dispatchEvent(new PopStateEvent("popstate")); });
  await page.waitForTimeout(500);
  const last = puts.at(-1)?.pos;
  assert.ok(last && Math.abs(last.sc - 0.4) < 0.03, `last save: ${JSON.stringify(last)}`);
  assert.ok(last.item > 20, `the paragraph rides along (${last.item})`);
});

test("paged reading remembers the page (M35)", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, puts } = await openReader(browser, t, { chapter: 2, settings: { mode: "page" } });
  await page.waitForTimeout(1500);
  await page.evaluate(() => {
    const box = document.querySelector("iframe").contentDocument.querySelector(".rd-content");
    box.scrollTo({ left: (box.scrollWidth - box.clientWidth) * 0.6, behavior: "instant" });
  });
  await page.waitForTimeout(5000);
  const last = puts.at(-1)?.pos;
  assert.ok(last && Math.abs(last.sc - 0.6) < 0.05, `last save: ${JSON.stringify(last)}`);
  assert.ok(last.item > 30, `the paragraph rides along (${last.item})`);
});
