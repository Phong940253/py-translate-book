// The reader's "Tìm trong sách" dialog must sit inside the window.
//
// Regression: the panel combined Tailwind's `-translate-x-1/2` (which compiles
// to the `translate` property in v4) with an `animate-scale-in` whose keyframes
// ended in `transform: translate(-50%, -50%)`. Both apply, so the dialog was
// shifted one extra half-width left and half-height up: measured at x=-32,
// y=-73 on a 1280x800 window, i.e. its title bar and search box were off the
// screen. The animation now animates `opacity`/`scale` only.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

async function openReaderWithSearch(browser, t, viewport) {
  const context = await browser.newContext({ viewport, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/html",
      body: "<html><body class=\"rd\"><p>Một đoạn văn.</p></body></html>",
    }),
  );
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ title: "Sách thử", author: "ai đó", total: 3, chapters: [], path: "test.epub" }),
    }),
  );
  await page.route("**/api/reader/chapter**", (route) =>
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
    "**/api/tts/cache/inspect**", "**/api/reader/search**",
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
  // On a phone the search entry point lives in the tools sheet, not in the
  // toolbar strip (seven 32px icons were a mis-tap generator).
  const searchButton = page.getByRole("button", { name: "Tìm trong sách" }).first();
  if (await searchButton.count()) {
    await searchButton.click();
  } else {
    await page.getByTestId("reader-more").click();
    await page.getByTestId("reader-menu").getByRole("button", { name: "Tìm trong sách" }).click();
  }
  await page.waitForSelector('[role="dialog"]');
  await page.waitForTimeout(400); // let the opening animation finish
  return page;
}

async function dialogGeometry(page) {
  return page.evaluate(() => {
    const dialog = document.querySelector('[role="dialog"]');
    const rect = dialog.getBoundingClientRect();
    const input = dialog.querySelector('input[type="search"]').getBoundingClientRect();
    return {
      viewport: { w: window.innerWidth, h: window.innerHeight },
      dialog: { x: rect.x, y: rect.y, w: rect.width, h: rect.height },
      input: { y: input.y, h: input.height },
      transform: getComputedStyle(dialog).transform,
      translate: getComputedStyle(dialog).translate,
    };
  });
}

for (const viewport of [{ width: 1280, height: 800 }, { width: 420, height: 850 }]) {
  test(`the search dialog stays on screen at ${viewport.width}x${viewport.height}`, async (t) => {
    const browser = await chromium.launch({ headless: true });
    t.after(() => browser.close());
    const page = await openReaderWithSearch(browser, t, viewport);
    const g = await dialogGeometry(page);
    const label = JSON.stringify(g);

    assert.ok(g.dialog.y >= 0, `dialog starts above the viewport: ${label}`);
    assert.ok(g.dialog.x >= 0, `dialog starts left of the viewport: ${label}`);
    assert.ok(g.dialog.x + g.dialog.w <= g.viewport.w + 1, `dialog overflows the right edge: ${label}`);
    assert.ok(g.dialog.y + g.dialog.h <= g.viewport.h + 1, `dialog overflows the bottom: ${label}`);

    // Centred horizontally (the animation must not add a second -50% shift).
    const centre = g.dialog.x + g.dialog.w / 2;
    assert.ok(
      Math.abs(centre - g.viewport.w / 2) <= 2,
      `dialog is not horizontally centred (centre ${centre} vs ${g.viewport.w / 2}): ${label}`,
    );
    // The search box itself must be visible, not clipped by the title bar.
    assert.ok(g.input.y >= 0 && g.input.y + g.input.h <= g.viewport.h, `search box off screen: ${label}`);
  });
}
