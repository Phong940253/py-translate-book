// One progress bar per screen, not two. On a phone the reader stacked the
// header's bar and the chapter bar right under it, so the same value appeared
// twice; the chapter bar (under the chapter name) is the one the desktop layout
// shows, so that is the one a phone keeps.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

async function openReader(browser, t, width) {
  const context = await browser.newContext({ viewport: { width, height: 780 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: "<html><body class='rd'><h2>Chương 7</h2><p>Một đoạn văn.</p><p>Đoạn nữa.</p></body></html>" }),
  );
  await page.route("**/api/reader/chapter**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ n: 7, title: "Chương 7", chars: 40, items: [{ i: 0, type: "h2", text: "Chương 7" }, { i: 1, type: "p", text: "Một đoạn văn." }, { i: 2, type: "p", text: "Đoạn nữa." }] }) }),
  );
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ title: "Sách thử", author: "", total: 20, chapters: [], path: "test.epub" }) }),
  );
  for (const pattern of ["**/api/reader/state**", "**/api/reader/toc**", "**/api/tts/cache/inspect**", "**/api/tts/cache/status**", "**/api/reader/annotations**", "**/api/music**"]) {
    await page.route(pattern, (route) => route.fulfill({ status: 200, contentType: "application/json", body: "{}" }));
  }
  await page.route("**/api/tts/voices**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ state: "ready", voices: [] }) }),
  );
  await page.goto(`${baseUrl}read?path=test.epub&n=7`, { waitUntil: "domcontentloaded" });
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  await page.waitForTimeout(400);
  return page;
}

async function bars(page) {
  return page.evaluate(() =>
    ["reader-progress-header", "reader-progress-chapter"].map((id) => {
      const node = document.querySelector(`[data-testid="${id}"]`);
      if (!node) return { id, shown: false, top: 0 };
      const box = node.getBoundingClientRect();
      return { id, shown: box.height > 0 && box.width > 0, top: Math.round(box.top) };
    }),
  );
}

test("a phone shows one progress bar, under the chapter name", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t, 390);
  const shown = (await bars(page)).filter((bar) => bar.shown);
  assert.equal(shown.length, 1, `expected one bar, saw ${shown.map((bar) => bar.id).join(", ")}`);
  assert.equal(shown[0].id, "reader-progress-chapter");
  const chapterLabel = await page.getByRole("button", { name: /Mục lục/ }).first().boundingBox();
  assert.ok(chapterLabel, "the chapter bar was not rendered");
  assert.ok(shown[0].top >= chapterLabel.y, "the bar is not below the chapter name");
});

test("desktop keeps its single bar too", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t, 1280);
  const shown = (await bars(page)).filter((bar) => bar.shown);
  assert.equal(shown.length, 1, `expected one bar, saw ${shown.map((bar) => bar.id).join(", ")}`);
  assert.equal(shown[0].id, "reader-progress-header");
});
