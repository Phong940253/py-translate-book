// Two devices, one book: the reading position lives in `<book>.reader.json` on
// the server, so a phone and a desktop share it. What was missing was noticing:
// each page loaded the sidecar once and then kept saving its own stale copy, so
// the desktop stayed on chapter 3 while the phone read chapter 9 — and the next
// desktop save could pull the phone back.
//
// These tests mock the sidecar (and let it change underneath the page) to pin
// the three rules: follow the other device forward, never follow it back, and
// send only the keys this reader owns.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";
const TOTAL = 12;

function chapterItems(n) {
  return [
    { i: 0, type: "h2", text: `Chương ${n}` },
    { i: 1, type: "p", text: `Nội dung chương ${n}.` },
  ];
}

function docHtml(n) {
  return `<html><body class="rd"><div class="rd-content"><h2>Chương ${n}</h2><p>Nội dung chương ${n}.</p></div></body></html>`;
}

function currentChapter(page) {
  return page.evaluate(() => {
    const match = window.location.search.match(/[?&]n=(\d+)/);
    return match ? Number(match[1]) : null;
  });
}

async function waitForChapter(page, n, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if ((await currentChapter(page)) === n) return;
    await page.waitForTimeout(150);
  }
  throw new Error(`stayed on chapter ${await currentChapter(page)}, wanted ${n}`);
}

/** Fake server-side sidecar that the test can move like another device would. */
function makeServer(initialChapter) {
  const server = {
    rev: 1,
    state: { pos: { v: 2, ch: initialChapter }, settings: { size: 19 } },
    puts: [],
    get() {
      return { ...server.state, rev: server.rev };
    },
    moveTo(chapter) {
      server.rev += 1;
      server.state = { ...server.state, pos: { ...server.state.pos, ch: chapter } };
    },
  };
  return server;
}

async function openReader(browser, t, server, chapter) {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 900 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.route("**/api/reader/doc**", (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get("n") || 1);
    return route.fulfill({ status: 200, contentType: "text/html", body: docHtml(n) });
  });
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({
      json: { title: "Sách thử", author: "ai đó", total: TOTAL, chapters: [], path: "test.epub" },
    }),
  );
  await page.route("**/api/reader/chapter**", async (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get("n") || 1);
    return route.fulfill({ json: { n, title: `Chương ${n}`, items: chapterItems(n), chars: 40 } });
  });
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
  await page.route("**/api/reader/annotations**", (route) =>
    route.fulfill({ json: { anns: [] } }),
  );
  await page.route("**/api/reader/toc**", (route) =>
    route.fulfill({ json: { toc: [], landmarks: [], pages: [] } }),
  );

  await page.goto(`${baseUrl}read?path=test.epub&n=${chapter}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await waitForChapter(page, chapter);
  return page;
}

/** Pretend the user came back to this tab, which is when a jump is expected. */
async function focusTab(page) {
  await page.evaluate(() => {
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("focus"));
  });
}

test("a chapter read on the phone moves the idle desktop forward", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const server = makeServer(3);
  const page = await openReader(browser, t, server, 3);

  server.moveTo(9);
  await focusTab(page);

  await waitForChapter(page, 9);
  const toast = page.getByTestId("toast").first();
  await toast.waitFor({ timeout: 5000 });
  assert.match(await toast.innerText(), /chương 9/);
});

test("a device that is already ahead is not dragged backwards", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const server = makeServer(5);
  const page = await openReader(browser, t, server, 5);

  server.moveTo(2);
  await focusTab(page);
  await page.waitForTimeout(2500);
  assert.equal(await currentChapter(page), 5);
});

test("a save sends only the position and settings it owns", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const server = makeServer(1);
  // Something else the other device stored must survive this device's writes.
  server.state.bookmarks = [{ chapter: 2 }];
  const page = await openReader(browser, t, server, 1);

  await page.getByRole("button", { name: /Chương sau|Sau|›/ }).first().click().catch(() => undefined);
  await page.waitForTimeout(1500);

  assert.ok(server.puts.length > 0, "the reader saved at least once");
  for (const body of server.puts) {
    // Only the keys this reader owns: a device that opened the book hours ago
    // must not write back an old copy of everything else.
    assert.deepEqual(Object.keys(body.state).sort(), ["pos", "settings"]);
    assert.ok(body.state.pos.pct >= 1 && body.state.pos.pct <= 100, `pct ${body.state.pos.pct}`);
  }
  assert.ok(server.state.bookmarks, "the other device's key survived");
});
