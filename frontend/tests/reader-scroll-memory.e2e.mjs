// Coming back to a book used to land on the *top* of the chapter: the sidecar
// only remembered which chapter, and a chapter of this app is ~11 000
// characters (26 phone screens). Reloading, evicting the PWA or opening the
// book on the next day all put the reader 25 screens above where they stopped.
//
// What is saved is a *share* of the scrollable span (0…1), not a pixel offset:
// pixels point at a different line as soon as the type size, the window width
// or the font changes — and all three are adjustable mid-chapter.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";
const TOTAL = 12;
const CHAPTER = 3;
const PARAGRAPHS = 140;

function chapterItems() {
  const items = [{ i: 0, type: "h2", text: `Chương ${CHAPTER}` }];
  for (let n = 1; n <= PARAGRAPHS; n += 1) items.push({ i: n, type: "p", text: `Đoạn ${n} của chương.` });
  return items;
}

function docHtml() {
  const body = Array.from({ length: PARAGRAPHS }, (_, n) => `<p>Đoạn ${n + 1} của chương.</p>`).join("");
  return `<html><head><style>
    html,body{margin:0;padding:0}
    body{font:16px/1.7 serif;padding:12px 18px}
    p{margin:0 0 14px}
  </style></head>
  <body><div class="rd-content"><h2>Chương ${CHAPTER}</h2>${body}</div></body></html>`;
}

function makeServer(initialPos) {
  const server = {
    rev: 1,
    state: { pos: { v: 2, ch: CHAPTER, ...initialPos }, settings: { size: 19 } },
    puts: [],
    get() {
      return { ...server.state, rev: server.rev };
    },
  };
  return server;
}

async function openReader(browser, t, server) {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 900 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: docHtml() }),
  );
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({
      json: { title: "Sách thử", author: "ai đó", total: TOTAL, chapters: [], path: "scroll.epub" },
    }),
  );
  await page.route("**/api/reader/chapter**", (route) =>
    route.fulfill({ json: { n: CHAPTER, title: `Chương ${CHAPTER}`, items: chapterItems(), chars: 9000 } }),
  );
  await page.route("**/api/reader/state**", async (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON();
      server.puts.push(body);
      server.state = { ...server.state, ...body.state };
      server.rev += 1;
      return route.fulfill({ json: { ok: true, rev: server.rev } });
    }
    return route.fulfill({ json: server.get() });
  });
  await page.route("**/api/reader/annotations**", (route) => route.fulfill({ json: { anns: [] } }));
  await page.route("**/api/reader/toc**", (route) =>
    route.fulfill({ json: { toc: [], landmarks: [], pages: [] } }),
  );

  await page.goto(`${baseUrl}read?path=scroll.epub&n=${CHAPTER}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.waitForFunction(
    () => {
      const frame = document.querySelector("iframe");
      const doc = frame && frame.contentDocument;
      const view = doc && (doc.scrollingElement || doc.documentElement);
      return Boolean(view && view.scrollHeight - view.clientHeight > 2000);
    },
    null,
    { timeout: 20000 },
  );
  return page;
}

/** Scroll the chapter, as a wheel or a finger would. */
function scrollChapter(page, share) {
  return page.evaluate((sc) => {
    const frame = document.querySelector("iframe");
    const doc = frame.contentDocument;
    const view = doc.scrollingElement || doc.documentElement;
    view.scrollTop = Math.round((view.scrollHeight - view.clientHeight) * sc);
  }, share);
}

function chapterShare(page) {
  return page.evaluate(() => {
    const frame = document.querySelector("iframe");
    const doc = frame.contentDocument;
    const view = doc.scrollingElement || doc.documentElement;
    const span = view.scrollHeight - view.clientHeight;
    return span > 0 ? view.scrollTop / span : -1;
  });
}

test("scrolling inside a chapter is remembered, not just the chapter number", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const server = makeServer({});
  const page = await openReader(browser, t, server);

  await scrollChapter(page, 0.5);
  const deadline = Date.now() + 15000;
  let saved = null;
  while (Date.now() < deadline) {
    saved = server.puts.map((put) => put.state?.pos).find((pos) => pos && Number.isFinite(pos.sc) && pos.sc > 0.02);
    if (saved) break;
    await page.waitForTimeout(250);
  }
  assert.ok(saved, `no scroll position was saved within 15 s (saves: ${JSON.stringify(server.puts)})`);
  assert.equal(saved.ch, CHAPTER);
  assert.ok(saved.sc > 0.3 && saved.sc < 0.7, `saved scroll share ${saved.sc} should be near the middle`);
  // The paragraph at the top of the screen rides along, so a bookmark or a TTS
  // resume can start from it without re-measuring the document.
  assert.ok(Number.isFinite(saved.item), "the item at the top of the viewport is part of the position");
});

test("reopening the book returns to the line, not to the top of the chapter", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const server = makeServer({ sc: 0.5, item: 70 });
  const page = await openReader(browser, t, server);

  // The restore happens after `load` and is re-applied once ~400 ms later when
  // faces and images have settled, so sample after that.
  await page.waitForTimeout(1200);
  const share = await chapterShare(page);
  assert.ok(share > 0.4 && share < 0.6, `reopened at ${(share * 100).toFixed(1)}% of the chapter, wanted ~50%`);

  // Nothing was scrolled by the reader, so the restored place must not be
  // immediately re-saved as "dirty" with a different value.
  const moved = server.puts
    .map((put) => put.state?.pos)
    .filter((pos) => pos && Number.isFinite(pos.sc) && pos.sc > 0.02);
  for (const pos of moved) assert.ok(Math.abs(pos.sc - 0.5) < 0.06, `a save reported ${pos.sc}`);
});
