// Reader paragraph rhythm is a setting, not a constant.
//
// The old in-page stylesheet used a fixed `p{margin:0 0 .8em}`, which on the
// default 19 px / 1.78 body is a 15 px gap — a third of a line, so on a long
// chapter every paragraph ran into the next. The gap is now expressed in
// line-heights (0.55 / 0.75 / 1) and has a first-line indent toggle next to it,
// and both are applied to the iframe the reader actually renders.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

async function openChapter(page) {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  const path = await page.evaluate(async () => {
    const response = await fetch("/api/library/items");
    const data = await response.json();
    for (const item of data.items || []) {
      const entry = item.preferred;
      if (entry && entry.kind === "translated" && entry.path) return entry.path;
    }
    return null;
  });
  if (!path) return false;
  await page.goto(`${baseUrl}read?path=${encodeURIComponent(path)}&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe", { timeout: 20000 });
  await page.waitForFunction(() => {
    const frame = document.querySelector("iframe");
    return Boolean(frame?.contentDocument?.querySelector(".rd-content p"));
  }, { timeout: 20000 });
  return true;
}

/* The chapter document appears before the reader writes the settings onto its
   <html>, and until then the paragraph is drawn with the stylesheet defaults —
   measuring there reads 0.75 no matter what the reader chose. Waiting for the
   variable (not for a sleep) keeps the assertions below honest. */
function waitForSettings(page) {
  return page.waitForFunction(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return Boolean(doc?.documentElement.style.getPropertyValue("--rd-gap"));
  }, { timeout: 20000 });
}

async function paragraphs(page) {
  await waitForSettings(page);
  return page.evaluate(() => {
    const doc = document.querySelector("iframe").contentDocument;
    const style = doc.defaultView.getComputedStyle(doc.querySelector(".rd-content p"));
    return {
      gap: Number.parseFloat(style.marginBottom),
      indent: Number.parseFloat(style.textIndent),
      lineHeight: Number.parseFloat(style.lineHeight),
    };
  });
}

test("the paragraph gap is a share of the line height, not a fixed 0.8em", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();

  if (!(await openChapter(page))) {
    t.skip("no translated book on this server");
    return;
  }

  const initial = await paragraphs(page);
  // Default is 0.75 line-heights: visible as a break, still tighter than a
  // blank line. The old constant was 0.45.
  assert.ok(
    initial.gap > initial.lineHeight * 0.7 && initial.gap < initial.lineHeight * 0.8,
    `default gap ${initial.gap}px should be ~0.75 of ${initial.lineHeight}px`,
  );
  assert.equal(initial.indent, 0, "indent is opt-in");

  // Widen it from the reading settings.
  await page.getByRole("button", { name: /Cài đặt|Giao diện/ }).first().click();
  await page.getByRole("button", { name: "Rộng" }).first().click();
  await page.waitForTimeout(300);
  const wide = await paragraphs(page);
  assert.ok(wide.gap > initial.gap + 4, `"Rộng" should widen the gap (${initial.gap} → ${wide.gap})`);

  await page.getByRole("button", { name: "1,5 chữ" }).first().click();
  await page.waitForTimeout(300);
  const indented = await paragraphs(page);
  assert.ok(indented.indent > 20, `indent should be about 1.5 characters, got ${indented.indent}px`);

  // And it must survive a reload — the settings live in localStorage and in the
  // reader state sidecar.
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe", { timeout: 20000 });
  await page.waitForFunction(() => Boolean(document.querySelector("iframe")?.contentDocument?.querySelector(".rd-content p")), { timeout: 20000 });
  const reloaded = await paragraphs(page);
  assert.ok(reloaded.gap > initial.gap + 4, "the wider gap must persist");
  assert.ok(reloaded.indent > 20, "the indent must persist");
});
