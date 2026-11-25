// Sentence highlights on a phone: they appeared, vanished, and landed on the
// wrong sentence. Three separate causes, each pinned here.
//
//  1. Android's native selection can hand back *element* boundaries
//     (`p, childIndex`) instead of text offsets. The reader only understood text
//     nodes, so a part came out either empty (no highlight at all) or stretched
//     to the end of the paragraph (a highlight on the wrong sentence).
//  2. The mark is rebuilt from its quote on every repaint. When the same words
//     appear twice, "first match wins" put the band on the earlier copy.
//  3. Repainting while the old mark is still in the DOM wrapped text that had
//     already been wrapped, so a second copy of the words grew each repaint.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

// Two paragraphs share a sentence on purpose: a highlight is identified by its
// text, and repeated dialogue is the normal case in a novel.
const PARAGRAPHS = [
  'Anh ấy nói: "Câu hai." Rồi im lặng rất lâu. Câu hai. Và thêm một câu nữa để dài.',
  'Sang đoạn khác. Câu hai. Nhưng lần này là đoạn thứ hai.',
  'Đoạn có <em>nhấn mạnh</em> ở giữa câu.',
];

function chapterPayload() {
  return {
    n: 1,
    title: "Chương 1",
    chars: 400,
    items: [
      { i: 0, type: "h2", text: "Chương 1" },
      ...PARAGRAPHS.map((text, index) => ({
        i: index + 1,
        type: "p",
        text: text.replace(/<[^>]+>/g, ""),
      })),
    ],
  };
}

async function openReader(browser, t, options = {}) {
  const context = await browser.newContext({ viewport: { width: 390, height: 780 }, serviceWorkers: "block" });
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
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ title: "Sách thử", author: "", total: 3, chapters: [], path: "test.epub" }) }),
  );
  await page.route("**/api/reader/chapter**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(chapterPayload()) }),
  );
  let slowRefetch = false;
  await page.route("**/api/reader/annotations**", async (route) => {
    const request = route.request();
    if (request.method() === "GET") {
      // A phone on the LAN can take a second to answer; the band must not wait
      // for it.
      if (slowRefetch) await new Promise((resolve) => setTimeout(resolve, 1500));
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ anns: saved }) });
    }
    slowRefetch = Boolean(options.slowRefetch);
    const body = JSON.parse(request.postData() || "{}");
    const ann = { ...body.ann, id: `ann${saved.length + 1}` };
    saved.push(ann);
    return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(ann) });
  });
  for (const pattern of [
    "**/api/reader/state**", "**/api/reader/toc**", "**/api/tts/cache/inspect**",
    "**/api/tts/cache/status**", "**/api/reader/search**", "**/api/music**",
  ]) {
    await page.route(pattern, (route) => route.fulfill({ status: 200, contentType: "application/json", body: "{}" }));
  }
  await page.route("**/api/tts/voices**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ state: "ready", default: "v1", voices: [] }) }),
  );

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  await page.waitForTimeout(600);   // motion features + first paint of the chapter
  return { page, saved };
}

/** Select with a *touch* selection: only `selectionchange`, no mouseup. */
async function selectByTouch(page, build) {
  await page.evaluate((source) => {
    const doc = document.querySelector("iframe").contentDocument;
    // eslint-disable-next-line no-new-func
    const makeRange = new Function("doc", source);
    const range = makeRange(doc);
    const selection = doc.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    doc.dispatchEvent(new Event("selectionchange", { bubbles: true }));
  }, build);
}

async function marks(page) {
  return page.evaluate(() => {
    const doc = document.querySelector("iframe").contentDocument;
    return [...doc.querySelectorAll(".rd-ann-mark")].map((mark) => {
      const paragraph = mark.closest("p") || mark.parentElement;
      const text = (paragraph?.textContent || "").replace(/\s+/g, " ");
      // Where the band actually sits: count the text before it, instead of
      // asking where those words first appear (a repeated sentence answers the
      // wrong question).
      let at = 0;
      const walker = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (mark.contains(node)) break;
        at += node.data.replace(/\s+/g, " ").length;
      }
      return {
        marked: mark.textContent,
        paragraph: text,
        at,
      };
    });
  });
}

test("a selection that ends on an element highlights the words, not the rest of the paragraph", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page, saved } = await openReader(browser, t);

  // Android hands back (em, childIndex) boundaries when the handles sit on a
  // formatted run — this is the exact shape that used to swallow the tail.
  await selectByTouch(page, `
    const paragraph = doc.querySelectorAll("p")[2];
    const start = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT).nextNode();
    const em = paragraph.querySelector("em");
    const range = doc.createRange();
    range.setStart(start, 0);
    range.setEnd(em, 1);           // element boundary, not a text offset
    return range;
  `);

  await page.getByRole("button", { name: "Đánh dấu Vàng" }).click();
  await page.waitForTimeout(500);

  assert.equal(saved.length, 1, "the highlight was not saved");
  assert.deepEqual(saved[0].parts?.map((part) => part.quote), ["Đoạn có nhấn mạnh"],
    "the saved quote followed the element boundary to the end of the paragraph");

  const painted = await marks(page);
  assert.equal(painted.length, 1);
  assert.equal(painted[0].marked, "Đoạn có nhấn mạnh", "the band covers the wrong words");
});

test("a selection whose start is the paragraph itself still highlights", async (t) => {
  // WebView's long press sometimes reports the *paragraph* as the container
  // with a child index (a whole-paragraph selection says `(p, 0)`). That used to
  // produce an empty part — the toolbar appeared and saving did nothing, which
  // is the "sometimes it does not highlight at all" half of the report.
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page, saved } = await openReader(browser, t);

  await selectByTouch(page, `
    const paragraph = doc.querySelectorAll("p")[1];
    const range = doc.createRange();
    range.setStart(paragraph, 0);
    range.setEnd(paragraph, paragraph.childNodes.length);
    return range;
  `);

  await page.getByRole("button", { name: "Đánh dấu Vàng" }).click();
  await page.waitForTimeout(500);

  assert.equal(saved.length, 1, "a whole-paragraph selection was not saved");
  assert.equal(saved[0].parts?.[0]?.quote, "Sang đoạn khác. Câu hai. Nhưng lần này là đoạn thứ hai.");
  const painted = await marks(page);
  assert.equal(painted.length, 1);
  assert.equal(painted[0].marked, "Sang đoạn khác. Câu hai. Nhưng lần này là đoạn thứ hai.");
});

test("the second copy of a repeated sentence is the one that gets the band", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page, saved } = await openReader(browser, t);

  // The second "Câu hai." in paragraph 1, with text before and after it.
  await selectByTouch(page, `
    const paragraph = doc.querySelectorAll("p")[0];
    const node = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT).nextNode();
    const text = node.data;
    const at = text.lastIndexOf("Câu hai.");
    const range = doc.createRange();
    range.setStart(node, at);
    range.setEnd(node, at + "Câu hai.".length);
    return range;
  `);

  await page.getByRole("button", { name: "Đánh dấu Vàng" }).click();
  await page.waitForTimeout(500);
  assert.equal(saved.length, 1);

  const painted = await marks(page);
  assert.equal(painted.length, 1, `expected one band, saw ${painted.length}`);
  const paragraph = PARAGRAPHS[0].replace(/\s+/g, " ");
  assert.equal(painted[0].marked, "Câu hai.");
  assert.equal(painted[0].at, paragraph.lastIndexOf("Câu hai."),
    "the band landed on the first copy of the sentence instead of the selected one");

  // Repainting (the annotation list refetches after every save) must not walk
  // the band to the other copy, and must not stack a second band on top.
  await page.waitForTimeout(800);
  const again = await marks(page);
  assert.equal(again.length, 1, `repainting duplicated the band (${again.length})`);
  assert.equal(again[0].at, paragraph.lastIndexOf("Câu hai."), "the band moved on repaint");
});

test("a repaint keeps exactly one band per highlight and does not grow it", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);

  await selectByTouch(page, `
    const paragraph = doc.querySelectorAll("p")[1];
    const node = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT).nextNode();
    const range = doc.createRange();
    range.setStart(node, 12);
    range.setEnd(node, 12 + "Câu hai.".length);
    return range;
  `);
  await page.getByRole("button", { name: "Đánh dấu Vàng" }).click();
  await page.waitForTimeout(400);

  const first = await marks(page);
  assert.equal(first.length, 1, "the highlight was not painted");
  const before = first[0].marked;

  // Read aloud wraps sentences inside the same paragraph while the band exists;
  // each of those repaints used to re-wrap the already-wrapped words.
  for (let round = 0; round < 3; round += 1) {
    await page.evaluate(() => {
      const doc = document.querySelector("iframe").contentDocument;
      const paragraph = doc.querySelectorAll("p")[1];
      for (const span of [...paragraph.querySelectorAll(".rd-tts-sent")]) {
        span.replaceWith(...span.childNodes);
      }
      const node = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT).nextNode();
      const span = doc.createElement("span");
      span.className = "rd-tts-sent";
      const range = doc.createRange();
      range.setStart(node, 0);
      range.setEnd(node, Math.min(6, node.length));
      range.surroundContents(span);
      doc.dispatchEvent(new Event("selectionchange", { bubbles: true }));
    });
    await page.waitForTimeout(200);
  }
  await page.waitForTimeout(600);

  const after = await marks(page);
  assert.equal(after.length, 1, `repainting duplicated the band (${after.length})`);
  assert.equal(after[0].marked, before, "the band grew while the chapter was repainted");
});

test("the band appears before the highlight list has come back", async (t) => {
  // The save paints nothing by itself: the band used to wait for the refetched
  // list, so on a slow link the words stayed unhighlighted for a second — and a
  // failed refetch meant the highlight never appeared at all.
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const { page } = await openReader(browser, t, { slowRefetch: true });

  await selectByTouch(page, `
    const paragraph = doc.querySelectorAll("p")[1];
    const node = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT).nextNode();
    const range = doc.createRange();
    range.setStart(node, 0);
    range.setEnd(node, 12);
    return range;
  `);
  const started = Date.now();
  await page.getByRole("button", { name: "Đánh dấu Vàng" }).click();

  await page.frameLocator("iframe").locator(".rd-ann-mark").first().waitFor({ state: "visible", timeout: 1200 });
  const waited = Date.now() - started;
  assert.ok(waited < 1000, `the band waited ${waited}ms for the refetched list`);
});
