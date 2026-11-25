// The phone's tool sheet, and the three dots that open it.
//
// It used to be a plain Radix dialog: it appeared instantly and vanished
// instantly, and the button above it gave no sign it was pressed. This pins the
// two things a person notices — the sheet slides up from the bottom and slides
// back down, and the dots turn a quarter while it is open.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

async function openReader(browser, t) {
  const context = await browser.newContext({ viewport: { width: 390, height: 780 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: "<html><body class='rd'><h2>Chương 7</h2><p>Một đoạn văn.</p><p>Đoạn nữa.</p></body></html>" }),
  );
  await page.route("**/api/reader/chapter**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ n: 7, title: "Chương 7", chars: 40, items: [{ i: 0, type: "h2", text: "Chương 7" }, { i: 1, type: "p", text: "Một đoạn văn." }] }) }),
  );
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ title: "Sách thử", author: "", total: 20, chapters: [], path: "test.epub" }) }),
  );
  for (const pattern of ["**/api/reader/state**", "**/api/reader/toc**", "**/api/reader/annotations**", "**/api/music**"]) {
    await page.route(pattern, (route) => route.fulfill({ status: 200, contentType: "application/json", body: "{}" }));
  }
  await page.route("**/api/tts/**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ state: "ready", voices: [] }) }),
  );
  await page.goto(`${baseUrl}read?path=test.epub&n=7`, { waitUntil: "domcontentloaded" });
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  return page;
}

test("the tool sheet slides up and the dots turn while it is open", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  // The motion feature bundle arrives in its own chunk after the first paint
  // (`MotionProvider`). A tap in the first ~half second rides the CSS fallback,
  // so wait for the real thing — this test is about the animation, and the
  // fallback is covered by the app still working.
  await page.waitForTimeout(800);

  // Clicked and sampled inside the page: an entrance is 260 ms, and a round
  // trip to Node between samples could miss all of it.
  const trail = await page.evaluate(async () => {
    const out = [];
    const button = document.querySelector('[data-testid="reader-more"]');
    button.click();
    const started = performance.now();
    while (performance.now() - started < 900) {
      await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
      const panel = document.querySelector('[data-testid="reader-menu"]');
      const dots = document.querySelector('[data-testid="reader-more"] svg');
      if (!panel) { out.push({ t: Math.round(performance.now() - started), y: null, rotate: null }); continue; }
      const matrix = new DOMMatrixReadOnly(getComputedStyle(panel).transform);
      // Tailwind v4 rotates with the `rotate` property, not with `transform`.
      const dotsStyle = dots ? getComputedStyle(dots) : null;
      const dotsMatrix = dotsStyle && dotsStyle.transform !== "none" ? new DOMMatrixReadOnly(dotsStyle.transform) : null;
      const dotsAngle = dotsStyle
        ? (dotsStyle.rotate && dotsStyle.rotate !== "none"
            ? parseFloat(dotsStyle.rotate)
            : dotsMatrix ? Math.atan2(dotsMatrix.b, dotsMatrix.a) * (180 / Math.PI) : 0)
        : null;
      out.push({
        t: Math.round(performance.now() - started),
        y: Math.round(matrix.m42),
        rotate: dotsAngle === null ? null : Math.round(dotsAngle),
      });
    }
    return out;
  });

  const shown = trail.filter((row) => row.y !== null);
  assert.ok(shown.length > 3, "the sheet never appeared");
  const first = shown[0];
  const settled = shown.at(-1);
  assert.ok(first.y > 40, `the sheet did not slide in (started at ${first.y}px)`);
  assert.ok(Math.abs(settled.y) <= 1, `the sheet did not settle (ended at ${settled.y}px)`);
  const moves = new Set(shown.map((row) => row.y)).size;
  assert.ok(moves > 2, `the sheet jumped instead of sliding (${moves} distinct positions)`);
  assert.ok(settled.rotate !== null && Math.abs(Math.abs(settled.rotate) - 90) <= 6,
    `the dots did not turn while the sheet was open (${settled.rotate}deg)`);
});

test("the sheet slides back down instead of disappearing", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);

  await page.click('[data-testid="reader-more"]');
  await page.waitForSelector('[data-testid="reader-menu"]', { state: "visible" });
  await page.waitForTimeout(500);   // let the entrance finish

  const trail = await page.evaluate(async () => {
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    const out = [];
    const started = performance.now();
    while (performance.now() - started < 1200) {
      await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
      const panel = document.querySelector('[data-testid="reader-menu"]');
      const matrix = panel ? new DOMMatrixReadOnly(getComputedStyle(panel).transform) : null;
      out.push({ t: Math.round(performance.now() - started), present: Boolean(panel), y: matrix ? Math.round(matrix.m42) : null });
    }
    return out;
  });

  const stillThere = trail.filter((row) => row.present && row.y !== null);
  assert.ok(stillThere.length >= 2, "the sheet was yanked instead of sliding away");
  assert.ok(stillThere.at(-1).y > stillThere[0].y, "the sheet did not move down on the way out");
  assert.equal(trail.at(-1).present, false, "the sheet never left the DOM");
});
