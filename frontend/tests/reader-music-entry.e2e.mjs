// The reader must not carry a second entry point for background music.
//
// Asked: "Nên xóa nút Nhạc nền vì không cần thiết, chức năng đã có sẵn trong
// read aloud panel". The toolbar button (and the drawer it opened) are gone;
// the music controls stay in the read-aloud panel, which this test checks is
// still there and working.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/v2/";

async function openReader(browser, t) {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.route("**/v2/doc**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/html",
      body: '<html><body class="rd"><p>Một đoạn văn.</p></body></html>',
    }),
  );
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ title: "Sách thử", author: "ai đó", total: 3, chapters: [], path: "test.epub" }),
    }),
  );
  await page.route("**/api/v2/reader/chapter**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        n: 1,
        title: "Chương 1",
        items: [{ i: 0, type: "h2", text: "Chương 1" }, { i: 1, type: "p", text: "Một đoạn văn." }],
        chars: 20,
      }),
    }),
  );
  for (const pattern of [
    "**/api/reader/state**", "**/api/reader/annotations**", "**/api/reader/toc**",
    "**/api/tts/cache/inspect**", "**/api/tts/cache/status**", "**/api/reader/search**",
    "**/api/v2/music**",
  ]) {
    await page.route(pattern, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: "{}" }),
    );
  }
  await page.route("**/api/tts/voices**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ state: "ready", default: "v1", voices: [{ id: "v1", label: "Giọng 1" }] }),
    }),
  );

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  return page;
}

test("the reader toolbar has no background-music button", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);

  const count = await page.getByRole("button", { name: "Nhạc nền", exact: true }).count();
  assert.equal(count, 0, "the reader still shows a Nhạc nền toolbar button");
});

test("the read-aloud panel still carries the music controls", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);

  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.waitForSelector('[role="dialog"]');

  const panel = page.locator('[role="dialog"]').last();
  await panel.getByRole("heading", { name: "Nhạc nền" }).waitFor({ state: "visible" });
  assert.equal(await panel.locator('input[type="range"]').count() > 0, true,
    "no music volume slider in the read-aloud panel");
});
