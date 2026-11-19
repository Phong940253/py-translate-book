// Layout stability: a spinner that is replaced by real content moves everything
// below it. These routes reserve the final box (skeletons) instead, so the
// measured cumulative layout shift has to stay under 0.02 — "good" per web.dev
// is < 0.1, but a page that only reaches "good" still visibly jumps.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";
const LIMIT = 0.02;

const routes = ["library", "statistics", "keys", "dashboard", "music"];

async function measure(page, path) {
  await page.goto(`${baseUrl}${path}`, { waitUntil: "domcontentloaded" });
  // Long enough that a failed request, a retry or a cold cache has landed: the
  // shift is counted from navigation, so waiting less only hides real shifts
  // under load. The suite runs four browsers at once.
  await page.waitForTimeout(4000);
  return page.evaluate(() => {
    const shifts = window.__shifts || [];
    return {
      cls: Math.round(shifts.reduce((sum, entry) => sum + entry.value, 0) * 10000) / 10000,
      worst: shifts
        .sort((a, b) => b.value - a.value)
        .slice(0, 3)
        .map((entry) => ({
          value: Math.round(entry.value * 1000) / 1000,
          at: Math.round(entry.at),
          sources: (entry.sources || []).map((source) => `${source.node?.tagName}.${String(source.node?.className || "").slice(0, 30)}`),
        })),
    };
  });
}

test("pages do not jump while data loads", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  // Phone width is the worst case: every line that wraps adds a row of height.
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.addInitScript(() => {
    window.__shifts = [];
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.hadRecentInput) continue;
        window.__shifts.push({
          value: entry.value,
          at: entry.startTime,
          sources: (entry.sources || []).map((source) => ({ node: source.node })),
        });
      }
    }).observe({ type: "layout-shift", buffered: true });
  });

  for (const route of routes) {
    const { cls, worst } = await measure(page, route);
    assert.ok(
      cls <= LIMIT,
      `${route} shifts ${cls} (limit ${LIMIT}); worst: ${JSON.stringify(worst)}`,
    );
  }
});
