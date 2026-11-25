// Select across paragraphs → the toolbar must appear, and the saved highlight
// must come back as one mark per paragraph. Also: the toolbar is anchored to the
// bottom of the screen, so it has to clear the read-aloud bar instead of
// covering it.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const PARAGRAPHS = [
  "Đoạn thứ nhất có chữ để chọn. Câu hai.",
  "Đoạn thứ hai cũng dài vừa phải. Câu hai.",
  "Đoạn thứ ba kết thúc phần chọn. Câu hai.",
];

function wav(seconds, sampleRate = 8000) {
  const samples = Math.max(1, Math.floor(seconds * sampleRate));
  const buf = Buffer.alloc(44 + samples * 2);
  buf.write("RIFF", 0);
  buf.writeUInt32LE(36 + samples * 2, 4);
  buf.write("WAVE", 8);
  buf.write("fmt ", 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(1, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 2, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write("data", 36);
  buf.writeUInt32LE(samples * 2, 40);
  return buf;
}

function frames(text) {
  const mid = Math.max(1, Math.floor(text.length / 2));
  const head = (header) => {
    const json = Buffer.from(JSON.stringify(header), "utf8");
    const len = Buffer.alloc(4);
    len.writeUInt32BE(json.length, 0);
    return Buffer.concat([len, json]);
  };
  const piece = (header) => {
    const bytes = wav(0.4);
    const len = Buffer.alloc(4);
    len.writeUInt32BE(bytes.length, 0);
    return Buffer.concat([head(header), len, bytes]);
  };
  return Buffer.concat([
    piece({ i: 0, s: 0, e: mid, d: 0.4, sr: 8000, final: false }),
    piece({ i: 1, s: mid, e: text.length, d: 0.4, sr: 8000, final: true }),
  ]);
}

async function openReader(browser, t) {
  const context = await browser.newContext({
    viewport: { width: 1100, height: 800 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();
  const saved = [];

  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/html",
      body: `<html><body class="rd"><h2>Chương 1</h2>${PARAGRAPHS.map((p) => `<p>${p}</p>`).join("")}</body></html>`,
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
        items: [
          { i: 0, type: "h2", text: "Chương 1" },
          ...PARAGRAPHS.map((text, index) => ({ i: index + 1, type: "p", text })),
        ],
        chars: 200,
      }),
    }),
  );
  // Annotations live in memory for the test, so a save can be read back exactly
  // like the reader does after `invalidateQueries`.
  await page.route("**/api/reader/annotations**", (route) => {
    const request = route.request();
    if (request.method() === "GET") {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ anns: saved }) });
    }
    const body = JSON.parse(request.postData() || "{}");
    const ann = { ...body.ann, id: "ann1" };
    saved.push(ann);
    return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(ann) });
  });
  for (const pattern of [
    "**/api/reader/state**", "**/api/reader/toc**", "**/api/tts/cache/inspect**",
    "**/api/tts/cache/status**", "**/api/reader/search**", "**/api/music**",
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
  await page.route("**/api/tts/stream", (route) => {
    const body = JSON.parse(route.request().postData() || "{}");
    route.fulfill({ status: 200, contentType: "application/octet-stream", body: frames(String(body.text || "x")) });
  });

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  return { page, saved };
}

/** Select from the middle of paragraph `from` to the middle of paragraph `to`. */
async function selectAcross(page, from, to) {
  await page.evaluate(({ from, to }) => {
    const doc = document.querySelector("iframe").contentDocument;
    const paragraphs = doc.querySelectorAll("p");
    // Read-aloud wraps sentences in spans, so the first child is not always a
    // text node: take the first text node inside the paragraph.
    const textNode = (element) => {
      const walker = doc.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      return walker.nextNode();
    };
    const startNode = textNode(paragraphs[from]);
    const endNode = textNode(paragraphs[to]);
    const range = doc.createRange();
    range.setStart(startNode, Math.min(4, startNode.length));
    range.setEnd(endNode, Math.max(1, endNode.length - 4));
    const selection = doc.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    doc.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  }, { from, to });
  await page.waitForFunction(() => Boolean(document.querySelector('button[aria-label^="Đánh dấu"]')), null, {
    timeout: 10000,
  });
}

test("a selection across paragraphs shows the toolbar and saves one annotation per paragraph", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page, saved } = await openReader(browser, t);

  await selectAcross(page, 0, 2);

  const quoted = await page.locator(".line-clamp-2").first().textContent();
  assert.match(String(quoted), /thứ nhất/);
  assert.match(String(quoted), /Đoạn thứ ba/);

  await page.getByRole("button", { name: "Đánh dấu Vàng" }).click();
  await page.waitForFunction(
    () => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return (doc?.querySelectorAll(".rd-ann-yellow").length || 0) === 3;
    },
    null,
    { timeout: 10000 },
  );

  assert.equal(saved.length, 1, "the save was not sent once");
  assert.equal(saved[0].parts?.length, 3, "the annotation did not keep one quote per paragraph");
  assert.deepEqual(saved[0].parts.map((part) => part.item), [1, 2, 3]);
  assert.match(saved[0].parts[0].quote, /^thứ nhất/);
});

test("a long-press selection opens the bar without a mouseup", async (t) => {
  // Android's long-press selection — and the native handles a reader drags after
  // it — never fires `mouseup`, which is all the reader used to listen for, so
  // "Đọc từ đây" never appeared in the app. Only `selectionchange` is dispatched
  // here, exactly like a phone.
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);

  await page.evaluate(() => {
    const doc = document.querySelector("iframe").contentDocument;
    const paragraph = doc.querySelectorAll("p")[1];
    const walker = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT);
    const node = walker.nextNode();
    const range = doc.createRange();
    range.setStart(node, 0);
    range.setEnd(node, Math.min(12, node.length));
    const selection = doc.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    doc.dispatchEvent(new Event("selectionchange", { bubbles: true }));
  });

  const button = page.getByRole("button", { name: "Đọc từ đây" });
  await button.waitFor({ state: "visible", timeout: 10000 });
});

test("the selection toolbar stays above the read-aloud bar", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);

  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.waitForSelector('[role="dialog"]');
  await page.locator('[role="dialog"]').last().getByRole("button", { name: "Đọc chương" }).click();
  await page.waitForFunction(
    () => Boolean(document.querySelector("iframe")?.contentDocument?.querySelector(".rd-tts-active")),
    null,
    { timeout: 15000 },
  );
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !document.querySelector('[role="dialog"]'), null, { timeout: 10000 });

  await selectAcross(page, 0, 1);

  const geometry = await page.evaluate(() => {
    const toolbar = document.querySelector('button[aria-label^="Đánh dấu"]')?.closest("div.fixed");
    const ttsBar = document.querySelector('[aria-label="Dừng đọc"]')?.closest("div.fixed");
    const bgmBar = document.querySelector("audio")?.closest("div.fixed");
    if (!toolbar || !ttsBar) return null;
    return {
      toolbarBottom: toolbar.getBoundingClientRect().bottom,
      ttsTop: ttsBar.getBoundingClientRect().top,
      bgmTop: bgmBar ? bgmBar.getBoundingClientRect().top : null,
      ttsBarHeight: getComputedStyle(document.documentElement).getPropertyValue("--tts-bar-height"),
      ttsBarRectHeight: ttsBar.getBoundingClientRect().height,
      toolbarBottomStyle: getComputedStyle(toolbar).bottom,
      viewport: window.innerHeight,
    };
  });
  assert.ok(geometry, "the toolbar or the read-aloud bar was not found");
  // The sheet slides in from below (`animate-slide-up`), so measuring during the
  // entry animation reports it 16px lower than where it settles.
  await page.waitForTimeout(400);
  const settled = await page.evaluate(() => {
    const toolbar = document.querySelector('button[aria-label^="Đánh dấu"]')?.closest("div.fixed");
    const ttsBar = document.querySelector('[aria-label="Dừng đọc"]')?.closest("div.fixed");
    return {
      toolbarBottom: toolbar.getBoundingClientRect().bottom,
      ttsTop: ttsBar.getBoundingClientRect().top,
    };
  });
  assert.notEqual(String(geometry.ttsBarHeight).trim(), "", "--tts-bar-height was never published");
  assert.ok(
    settled.toolbarBottom <= settled.ttsTop + 1,
    `toolbar covers the read-aloud bar (toolbar bottom ${settled.toolbarBottom} > bar top ${settled.ttsTop})`,
  );
});

test("annotations use the warm palette of the old reader, not a bright band", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);

  await selectAcross(page, 0, 0);
  await page.getByRole("button", { name: "Đánh dấu Vàng" }).click();
  await page.waitForFunction(
    () => Boolean(document.querySelector("iframe")?.contentDocument?.querySelector(".rd-ann-yellow")),
    null,
    { timeout: 10000 },
  );

  const style = await page.evaluate(() => {
    const mark = document.querySelector("iframe").contentDocument.querySelector(".rd-ann-yellow");
    const computed = getComputedStyle(mark);
    return { background: computed.backgroundColor, radius: computed.borderRadius, padding: computed.padding };
  });
  // Restored 55%-alpha yellow from the pre-React reader (was a 32% Tailwind band).
  assert.equal(style.background, "rgba(255, 214, 91, 0.55)");
  assert.equal(style.radius, "3px");
  assert.equal(style.padding, "1px 0px");
});
