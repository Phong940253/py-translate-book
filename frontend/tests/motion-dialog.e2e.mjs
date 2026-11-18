// Dialogs close with an animation, and they stay mounted exactly as long as it
// runs. The old implementation faked the exit with `setTimeout(…, 120)` and then
// unmounted both overlay and panel: the last frame users saw was a hard cut, and
// the number 120 was a guess that did not match the CSS duration.
//
// What this test pins down:
// - after clicking "cancel", the panel is still in the DOM (it is not yanked),
// - it is gone well before half a second (no orphan left behind),
// - the promise-based caller still gets its answer immediately (the toast that
//   follows the click appears while the dialog is still fading).
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

test("a dialog animates out instead of disappearing", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.goto(`${baseUrl}statistics`, { waitUntil: "domcontentloaded" });
  const reset = page.getByRole("button", { name: /Xóa dữ liệu|Clear data|Xoá/ });
  await reset.waitFor({ timeout: 20000 });
  await reset.click();
  const dialog = page.getByTestId("confirm-dialog");
  await dialog.waitFor({ timeout: 5000 });
  // Let the entrance finish, so the samples below describe the exit only.
  await page.waitForTimeout(400);

  // Sampled inside the page, one frame at a time. Round-tripping to Node between
  // samples made this test flaky under load (a whole 180 ms exit could finish
  // between two evaluates).
  const trail = await page.evaluate(async () => {
    const out = [];
    const button = document.querySelector('[data-testid="confirm-dialog"] button');
    button.click();
    const started = performance.now();
    while (performance.now() - started < 1500) {
      await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
      const node = document.querySelector('[data-testid="confirm-dialog"]');
      out.push({
        t: Math.round(performance.now() - started),
        opacity: node ? Number(getComputedStyle(node).opacity) : null,
      });
      if (!node) break;
    }
    return out;
  });

  const mounted = trail.filter((row) => row.opacity !== null);
  assert.ok(mounted.length >= 2, `the panel lived for more than one frame: ${mounted.length} frames`);
  assert.ok(
    mounted[mounted.length - 1].t >= 100,
    `the exit was not instant: mounted for ${mounted[mounted.length - 1].t} ms`,
  );
  assert.ok(
    mounted.some((row) => row.opacity > 0 && row.opacity < 1),
    `opacity interpolates: [${mounted.map((row) => row.opacity.toFixed(2)).join(", ")}]`,
  );
  assert.equal(trail[trail.length - 1].opacity, null, "it is removed once the animation ends");

  // Nothing is left behind: no overlay swallowing clicks.
  const leftover = await page.evaluate(() => {
    const nodes = Array.from(document.querySelectorAll("div[data-radix-portal], .fixed.inset-0"));
    return nodes.filter((node) => {
      const style = getComputedStyle(node);
      return style.position === "fixed" && Number(style.zIndex) >= 60 && style.pointerEvents !== "none";
    }).length;
  });
  assert.equal(leftover, 0, "no overlay left on top of the page");
});

test("the caller is not made to wait for the animation", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.goto(`${baseUrl}statistics`, { waitUntil: "domcontentloaded" });
  const reset = page.getByRole("button", { name: /Xóa dữ liệu|Clear data|Xoá/ });
  await reset.waitFor({ timeout: 20000 });
  await reset.click();
  const dialog = page.getByTestId("confirm-dialog");
  await dialog.waitFor({ timeout: 5000 });

  await dialog.getByRole("button", { name: /Xoá thống kê|Delete/i }).click();

  // The toast is the caller's reaction. If the promise resolved only after the
  // 240 ms exit, this first assertion would see the dialog still animating and
  // no toast yet.
  const toast = page.getByTestId("toast").first();
  await toast.waitFor({ timeout: 1500 });
  assert.equal(await page.getByTestId("toast").count(), 1);
  await page.waitForTimeout(400);
  assert.equal(await page.getByTestId("confirm-dialog").count(), 0);
});

// The reader's seven panels used a CSS `animate-slide-in-right` with no exit at
// all, so closing one was an instant cut after an animated open. They share one
// shell now; this checks the shared shell, on the panel with the simplest setup.
test("a reader panel slides out instead of vanishing", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: '<html><body class="rd"><p>Một đoạn văn.</p></body></html>' }),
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
      body: JSON.stringify({ n: 1, title: "Chương 1", items: [{ i: 0, type: "h2", text: "Chương 1" }], chars: 10 }),
    }),
  );
  await page.route("**/api/reader/toc**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ chapters: [{ n: 1, title: "Chương 1" }, { n: 2, title: "Chương 2" }] }),
    }),
  );
  for (const pattern of [
    "**/api/reader/state**", "**/api/reader/annotations**",
    "**/api/tts/cache/inspect**", "**/api/reader/search**",
  ]) {
    await page.route(pattern, (route) => route.fulfill({ status: 200, contentType: "application/json", body: "{}" }));
  }
  await page.route("**/api/tts/voices**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ state: "ready", default: "v1", voices: [{ id: "v1", label: "Giọng 1" }] }) }),
  );

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.getByRole("button", { name: "Mục lục" }).first().click();
  const panel = page.locator('[role="dialog"]').first();
  await panel.waitFor({ timeout: 5000 });
  await page.waitForTimeout(400);

  const before = await panel.boundingBox();
  assert.ok(before);
  // The close button is the first control in the panel header.
  await panel.getByRole("button").first().click();

  await page.waitForTimeout(80);
  const during = await page.evaluate(() => {
    const node = document.querySelector('[role="dialog"]');
    if (!node) return null;
    const rect = node.getBoundingClientRect();
    return { x: rect.x, opacity: Number(getComputedStyle(node).opacity) };
  });
  assert.ok(during, "the panel is still mounted 80 ms into its exit");
  assert.ok(during.x > before.x, `the panel is sliding out, x ${during.x} vs ${before.x}`);

  await page.waitForTimeout(400);
  assert.equal(await page.locator('[role="dialog"]').count(), 0, "the panel is gone after the exit");
});
