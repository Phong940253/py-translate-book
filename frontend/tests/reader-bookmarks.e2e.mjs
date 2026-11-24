// A bookmark says "come back to this line", which is not what a highlight says
// ("this passage matters"). It has to survive the chapter being re-rendered, so
// it stores the paragraph index plus the share of the chapter scrolled — and it
// is not an annotation with an empty quote, which would break the quote lookup
// highlights rely on.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";
const CHAPTER = 2;
const PARAGRAPHS = Array.from({ length: 30 }, (_, n) => `Đoạn ${n + 1} của chương.`);

function docHtml() {
  const body = PARAGRAPHS.map((text) => `<p>${text}</p>`).join("");
  return `<html><head><style>body{font:16px/1.7 serif;padding:12px}p{margin:0 0 12px}</style></head>
  <body><div class="rd-content"><h2>Chương ${CHAPTER}</h2>${body}</div></body></html>`;
}

function items() {
  return [
    { i: 0, type: "h2", text: `Chương ${CHAPTER}` },
    ...PARAGRAPHS.map((text, n) => ({ i: n + 1, type: "p", text })),
  ];
}

async function openReader(browser, t) {
  const context = await browser.newContext({
    viewport: { width: 1100, height: 800 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();
  const puts = [];
  const server = { bookmarks: [], unbookmark: [] };

  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: docHtml() }),
  );
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({
      json: { title: "Sách thử", author: "ai đó", total: 5, chapters: [], path: "pin.epub" },
    }),
  );
  await page.route("**/api/reader/chapter**", (route) =>
    route.fulfill({ json: { n: CHAPTER, title: `Chương ${CHAPTER}`, items: items(), chars: 900 } }),
  );
  await page.route("**/api/reader/state**", async (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON();
      puts.push(body.state || {});
      if (body.state?.bookmarks) server.bookmarks.push(...body.state.bookmarks);
      if (body.state?.unbookmark) server.unbookmark.push(...body.state.unbookmark);
      return route.fulfill({ json: { ok: true } });
    }
    return route.fulfill({ json: { pos: { v: 2, ch: CHAPTER }, settings: {}, bookmarks: server.bookmarks } });
  });
  await page.route("**/api/reader/annotations**", (route) => route.fulfill({ json: { anns: [] } }));
  await page.route("**/api/reader/toc**", (route) =>
    route.fulfill({ json: { toc: [], landmarks: [], pages: [] } }),
  );

  await page.goto(`${baseUrl}read?path=pin.epub&n=${CHAPTER}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  // The chapter document is swapped once more after its first paint (the
  // reader re-renders with the loaded chapter); scrolling before that lands is
  // thrown away with the old document.
  await page.waitForTimeout(1500);
  return { page, puts, server };
}

/** Scroll the chapter and wait until the reader has noticed. The listener is
 *  attached after the document loads and a late document swap resets the
 *  offset, so the share has to hold for a moment before it counts. */
async function scrollTo(page, share) {
  for (let attempt = 0; attempt < 40; attempt += 1) {
    await page.evaluate((sc) => {
      const doc = document.querySelector("iframe").contentDocument;
      const view = doc.scrollingElement || doc.documentElement;
      const span = view.scrollHeight - view.clientHeight;
      if (span > 0) view.scrollTop = Math.round(span * sc);
    }, share);
    await page.waitForTimeout(400);
    const settled = await page.evaluate(() => {
      const doc = document.querySelector("iframe").contentDocument;
      const view = doc.scrollingElement || doc.documentElement;
      const span = view.scrollHeight - view.clientHeight;
      return span > 0 ? view.scrollTop / span : -1;
    });
    if (settled > share - 0.05 && settled < share + 0.05) return;
  }
  throw new Error(`the chapter never scrolled to ${share}`);
}

test("B pins the line being read, with enough to find it again", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page, puts } = await openReader(browser, t);

  await scrollTo(page, 0.4);
  await page.keyboard.press("b");
  await page.waitForTimeout(800);

  const pinned = puts.flatMap((state) => state.bookmarks || []);
  assert.equal(pinned.length, 1, `expected one bookmark, got ${JSON.stringify(puts)}`);
  assert.equal(pinned[0].ch, CHAPTER);
  assert.ok(pinned[0].id, "a bookmark needs an id so two devices can merge their lists");
  assert.ok(pinned[0].quote && pinned[0].quote.startsWith("Đoạn"), `bookmark quote was ${pinned[0].quote}`);
  assert.ok(pinned[0].sc > 0.2 && pinned[0].sc < 0.7, `bookmark scroll share was ${pinned[0].sc}`);
});

test("the notes panel lists the pin and can remove it", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page, server } = await openReader(browser, t);

  await scrollTo(page, 0.4);
  await page.keyboard.press("b");
  await page.waitForTimeout(800);

  await page.getByRole("button", { name: "Ghi chú & đánh dấu" }).first().click();
  await page.locator('[role="dialog"]').last().getByRole("button", { name: /Ghim/ }).click();
  const entry = page.locator('[role="dialog"]').last().getByText("Đoạn", { exact: false }).first();
  await entry.waitFor({ state: "visible", timeout: 10000 });

  await page.locator('[role="dialog"]').last().getByLabel("Bỏ ghim").first().click();
  await page.waitForFunction(() => true);
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline && server.unbookmark.length === 0) await page.waitForTimeout(200);
  assert.equal(server.unbookmark.length, 1, "removing a pin must be an explicit unbookmark request");
  assert.equal(server.unbookmark[0], server.bookmarks[0].id);
});
