// Every mutation must report its result somewhere the user is looking.
//
// Before this, a save wrote a paragraph under the form (or nothing at all), so
// a failure on a scrolled page looked like a success. The toast stack is the
// single place those results land now.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

test("clearing reading stats confirms with a toast, and the toast can be dismissed", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  // Reading stats are local-only, so the flow needs no API at all.

  await page.goto(`${baseUrl}statistics`);
  const reset = page.getByRole("button", { name: /Xóa dữ liệu|Clear data|Xoá/ });
  await reset.waitFor({ timeout: 20000 });
  await reset.click();
  // Clearing stats asks in the app's own dialog now, not with window.confirm.
  const dialog = page.getByTestId("confirm-dialog");
  await dialog.waitFor({ timeout: 5000 });
  await dialog.getByRole("button", { name: /Xoá thống kê|Delete/i }).click();

  const toast = page.getByTestId("toast").first();
  await toast.waitFor({ timeout: 5000 });
  assert.equal(await toast.getAttribute("data-kind"), "success");
  assert.match(await toast.innerText(), /thống kê/i);

  await toast.getByRole("button").click();
  await page.waitForTimeout(300);
  assert.equal(await page.getByTestId("toast").count(), 0);
});

test("a toast stack never hides the page it reports on", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 420, height: 850 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.goto(`${baseUrl}statistics`);
  const reset = page.getByRole("button", { name: /Xóa dữ liệu|Clear data|Xoá/ });
  await reset.waitFor({ timeout: 20000 });
  await reset.click();
  const dialog = page.getByTestId("confirm-dialog");
  await dialog.waitFor({ timeout: 5000 });
  await dialog.getByRole("button", { name: /Xoá thống kê|Delete/i }).click();
  const toast = page.getByTestId("toast").first();
  await toast.waitFor({ timeout: 5000 });

  const box = await toast.boundingBox();
  assert.ok(box, "toast has a box");
  // Inside the viewport, on a phone-sized screen too.
  assert.ok(box.x >= 0 && box.x + box.width <= 420 + 1, JSON.stringify(box));
  assert.ok(box.y >= 0 && box.y + box.height <= 850 + 1, JSON.stringify(box));
});
