// Toasts used to appear instantly and vanish instantly; dismissing one made the
// rest of the stack jump into its place. They now enter, leave and reflow with a
// layout animation, so the remaining messages slide instead of teleporting.
//
// The measurable claim is narrow and stable: after dismissing the top toast, the
// toast below it (a) has a running animation on it, and (b) ends up in the slot
// the dismissed toast occupied. Pixels in between are the browser's business.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

async function clearStats(page) {
  const reset = page.getByRole("button", { name: /Xóa dữ liệu|Clear data|Xoá/ });
  await reset.waitFor({ timeout: 20000 });
  await reset.click();
  const dialog = page.getByTestId("confirm-dialog");
  await dialog.waitFor({ timeout: 5000 });
  await dialog.getByRole("button", { name: /Xoá thống kê|Delete/i }).click();
}

test("dismissing a toast slides the rest of the stack into place", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.goto(`${baseUrl}statistics`, { waitUntil: "domcontentloaded" });
  await clearStats(page);
  await page.getByTestId("toast").first().waitFor({ timeout: 5000 });
  await clearStats(page);
  await page.waitForFunction(() => document.querySelectorAll('[data-testid="toast"]').length === 2, undefined, { timeout: 5000 });
  // Let the entrance (and the older toast's move into its new slot) settle, so the
  // numbers below describe the dismissal and nothing else.
  await page.waitForTimeout(500);

  // Sampled inside the page: one frame at a time, no round trip in between.
  const trail = await page.evaluate(async () => {
    const all = () => Array.from(document.querySelectorAll('[data-testid="toast"]'));
    const before = all().map((node) => node.getBoundingClientRect().y);
    // Dismiss the lower (newest) toast: the stack is anchored to the bottom edge,
    // so the survivor above it has to move down into the freed slot. Dismissing
    // the upper one would leave the lower one exactly where it was.
    all()[1].querySelectorAll("button")[all()[1].querySelectorAll("button").length - 1].click();
    const out = [];
    const started = performance.now();
    while (performance.now() - started < 1500) {
      await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
      const node = all()[0];
      out.push({ t: Math.round(performance.now() - started), y: node ? node.getBoundingClientRect().y : null, n: all().length });
      if (out.length > 8 && out[out.length - 1].n === 1 && out[out.length - 5]?.n === 1) break;
    }
    return { before, out };
  });

  assert.equal(trail.before.length, 2);
  assert.ok(trail.before[1] > trail.before[0], "the second toast sits below the first");
  const [startY, landed] = [trail.before[0], trail.before[1]];

  const ys = trail.out.map((row) => row.y).filter((y) => y !== null);
  assert.ok(ys.length > 4, "the survivor stayed on screen while the stack reflowed");
  assert.ok(
    ys.every((y) => y <= landed + 1),
    `it only ever moved down: [${ys.map((y) => Math.round(y)).join(", ")}]`,
  );
  assert.ok(
    ys.some((y) => y > startY + 1 && y < landed - 1),
    `it was seen mid-slide between ${Math.round(startY)} and ${Math.round(landed)}: [${ys.map((y) => Math.round(y)).join(", ")}]`,
  );
  assert.ok(Math.abs(ys[ys.length - 1] - landed) < 8, `it settled in the freed slot: y ${ys[ys.length - 1]} vs ${landed}`);
  assert.equal(await page.getByTestId("toast").count(), 1, "only the dismissed toast is gone");
});

test("a toast is announced, then really removed", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 420, height: 850 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.goto(`${baseUrl}statistics`, { waitUntil: "domcontentloaded" });
  await clearStats(page);
  const toast = page.getByTestId("toast").first();
  await toast.waitFor({ timeout: 5000 });

  // The live region stays for the next message; only its child leaves.
  const live = await page.evaluate(() => document.querySelector('[aria-live="polite"]')?.getAttribute("aria-live"));
  assert.equal(live, "polite");

  await toast.getByRole("button").last().click();
  await page.waitForTimeout(400);
  assert.equal(await page.getByTestId("toast").count(), 0);
  const liveAfter = await page.evaluate(() => document.querySelector('[aria-live="polite"]')?.getAttribute("aria-live"));
  assert.equal(liveAfter, "polite", "the live region survives an empty stack");
});
