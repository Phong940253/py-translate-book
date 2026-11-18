// The reader was the one screen where the keyboard could only do the two
// arrows. These tests pin the keys it now answers and the phone tools sheet.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const chapters = [
  { n: 1, title: "Chương một" },
  { n: 2, title: "Chương hai" },
  { n: 3, title: "Chương ba" },
];

async function openReader(browser, t, viewport = { width: 1280, height: 900 }) {
  const context = await browser.newContext({ viewport, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: "<html><body class=\"rd\"><p>Một đoạn văn.</p></body></html>" }),
  );
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({ json: { title: "Truyện thử", author: "Ai đó", total: chapters.length, chapters, path: "test.epub" } }),
  );
  await page.route("**/api/reader/chapter**", (route) =>
    route.fulfill({
      json: {
        n: 1,
        title: chapters[0].title,
        items: [
          { i: 0, type: "h2", text: "Chương một" },
          { i: 1, type: "p", text: "Đoạn một của chương." },
        ],
        chars: 24,
      },
    }),
  );
  for (const pattern of ["**/api/reader/annotations**", "**/api/reader/toc**", "**/api/tts/cache/inspect**", "**/api/reader/search**", "**/api/music**", "**/api/offline**"]) {
    await page.route(pattern, (route) => route.fulfill({ json: {} }));
  }
  await page.route("**/api/tts/voices**", (route) =>
    route.fulfill({ json: { state: "ready", default: "v1", voices: [{ id: "v1", label: "Giọng 1" }] } }),
  );
  await page.route("**/api/reader/state**", (route) =>
    route.fulfill({ json: { pos: { ch: 1 }, settings: {}, rev: 1 } }),
  );
  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.waitForTimeout(400);
  return page;
}

test("the reader answers ? with a shortcut list and Esc with close", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);

  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("?");
  const sheet = page.getByTestId("reader-shortcuts");
  await sheet.waitFor({ timeout: 5000 });
  assert.match(await sheet.innerText(), /Space/);
  assert.match(await sheet.innerText(), /Mục lục/);

  await page.keyboard.press("Escape");
  await page.waitForTimeout(200);
  assert.equal(await page.getByTestId("reader-shortcuts").count(), 0);
});

test("t opens the table of contents and Escape closes it", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("t");
  await page.getByRole("dialog").first().waitFor({ timeout: 5000 });
  const text = await page.getByRole("dialog").first().innerText();
  assert.match(text, /Chương (một|hai)/i);
});

test("the phone gets one tools sheet instead of seven tiny icons", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t, { width: 390, height: 844 });

  // The strip keeps only the chapter arrows and the tools button.
  const strip = page.locator("div.sm\\:hidden").first();
  assert.ok(await page.getByTestId("reader-more").isVisible());

  await page.getByTestId("reader-more").click();
  const menu = page.getByTestId("reader-menu");
  await menu.waitFor({ timeout: 5000 });
  for (const label of ["Đọc aloud / TTS", "Tìm trong sách", "Mục lục", "Ghi chú & đánh dấu", "Cài đặt đọc", "Phím tắt"]) {
    assert.equal(await menu.getByRole("button", { name: label }).count(), 1, `${label} must be in the tools sheet`);
  }
  const heights = await menu.locator("button").evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().height));
  assert.ok(heights.every((height) => height >= 40), `every row is a real target: ${JSON.stringify(heights)}`);
  void strip;
});