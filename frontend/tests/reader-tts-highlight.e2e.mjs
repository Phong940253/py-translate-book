// The read-aloud highlight is a feature people use with the phone across the
// room, so it has to be visible: the paragraph being spoken is a card (tinted
// background + accent bar on the left) and the sentence inside it is a marker.
// It was a 6% tint of the text colour before — technically present, invisible
// in practice.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const PARAGRAPHS = [
  "Đoạn thứ nhất. Câu hai của đoạn một.",
  "Đoạn thứ hai. Câu hai của đoạn hai.",
  "Đoạn thứ ba. Câu hai của đoạn ba.",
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

/** One /api/tts/stream response: two sentences of the same paragraph. */
function frames(text) {
  const mid = Math.max(1, Math.floor(text.length / 2));
  const head = (header) => {
    const json = Buffer.from(JSON.stringify(header), "utf8");
    const len = Buffer.alloc(4);
    len.writeUInt32BE(json.length, 0);
    return Buffer.concat([len, json]);
  };
  const piece = (header) => {
    const bytes = wav(0.3);
    const len = Buffer.alloc(4);
    len.writeUInt32BE(bytes.length, 0);
    return Buffer.concat([head(header), len, bytes]);
  };
  return Buffer.concat([
    piece({ i: 0, s: 0, e: mid, d: 0.3, sr: 8000, final: false }),
    piece({ i: 1, s: mid, e: text.length, d: 0.3, sr: 8000, final: true }),
  ]);
}

async function openReader(browser, t) {
  const context = await browser.newContext({
    viewport: { width: 1100, height: 800 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();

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
  for (const pattern of [
    "**/api/reader/state**", "**/api/reader/annotations**", "**/api/reader/toc**",
    "**/api/tts/cache/inspect**", "**/api/tts/cache/status**", "**/api/reader/search**",
    "**/api/music**",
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
  // The engine is not loaded in automation: serve real audio frames instead of
  // a 503 so the highlight path runs end to end.
  await page.route("**/api/tts/stream", (route) => {
    const body = JSON.parse(route.request().postData() || "{}");
    route.fulfill({
      status: 200,
      contentType: "application/octet-stream",
      body: frames(String(body.text || "x")),
    });
  });

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  return page;
}

async function startReading(page) {
  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.waitForSelector('[role="dialog"]');
  await page.locator('[role="dialog"]').last().getByRole("button", { name: "Đọc chương" }).click();
  await page.waitForFunction(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return Boolean(doc?.querySelector(".rd-tts-active"));
  }, null, { timeout: 15000 });
}

const readHighlight = (page) =>
  page.evaluate(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    if (!doc) return null;
    const active = doc.querySelector(".rd-tts-active");
    const sentence = doc.querySelector(".rd-tts-sent");
    const style = active ? getComputedStyle(active) : null;
    return {
      activeText: active ? (active.textContent || "").slice(0, 20) : null,
      background: style?.backgroundColor || null,
      shadow: style?.boxShadow || null,
      padding: style ? `${style.paddingTop} ${style.paddingRight}` : null,
      sentenceText: sentence ? (sentence.textContent || "").slice(0, 20) : null,
      sentenceBackground: sentence ? getComputedStyle(sentence).backgroundColor : null,
      activeCount: doc.querySelectorAll(".rd-tts-active").length,
    };
  });

/** "rgba(127, 145, 255, 0.2)" or "color(srgb ... / 0.2)" → 0.2 */
function alphaOf(color) {
  if (!color) return 0;
  const rgba = color.match(/rgba?\([^)]*?,\s*([\d.]+)\)$/);
  if (rgba) return Number(rgba[1]);
  const modern = color.match(/\/\s*([\d.]+)\s*\)$/);
  if (modern) return Number(modern[1]);
  return 1;
}

test("the paragraph being read is a visible card, not a 6% tint", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  await startReading(page);
  // The sentence mark follows `timeupdate`, so it appears a moment after the
  // card does.
  await page.waitForFunction(
    () => Boolean(document.querySelector("iframe")?.contentDocument?.querySelector(".rd-tts-sent")),
    null,
    { timeout: 15000 },
  );

  const first = await readHighlight(page);
  assert.equal(first.activeText, PARAGRAPHS[0].slice(0, 20), "the first paragraph is not the highlighted one");
  assert.ok(alphaOf(first.background) >= 0.15, `paragraph tint is too faint: ${first.background}`);
  assert.match(String(first.shadow), /inset/, "the paragraph card has no accent bar");
  assert.equal(first.padding, "4px 8px", "the paragraph card has no padding, so the tint hugs the text");
  assert.equal(first.activeCount, 1, "more than one paragraph is highlighted");
  assert.ok(alphaOf(first.sentenceBackground) >= 0.3, `the spoken sentence is not marked: ${first.sentenceBackground}`);

  // The card follows the playhead.
  await page.waitForFunction(
    (expected) => {
      const doc = document.querySelector("iframe")?.contentDocument;
      const active = doc?.querySelector(".rd-tts-active");
      return Boolean(active && (active.textContent || "").startsWith(expected));
    },
    "Đoạn thứ hai",
    { timeout: 15000 },
  );
  const second = await readHighlight(page);
  assert.equal(second.activeText, PARAGRAPHS[1].slice(0, 20));
  assert.equal(second.activeCount, 1, "the previous paragraph kept its card");
});

test("stopping clears the card and the sentence mark", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  await startReading(page);
  assert.ok((await readHighlight(page)).activeText, "the card never appeared, so the stop case proves nothing");

  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !document.querySelector('[role="dialog"]'), null, { timeout: 10000 });
  await page.getByRole("button", { name: "Dừng đọc", exact: true }).first().click();

  await page.waitForFunction(
    () => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return Boolean(doc) && !doc.querySelector(".rd-tts-active") && !doc.querySelector(".rd-tts-sent");
    },
    null,
    { timeout: 10000 },
  );
  const after = await readHighlight(page);
  assert.equal(after.activeText, null, "the paragraph card survived the stop");
  assert.equal(after.sentenceText, null, "the sentence mark survived the stop");
});

test("the read-aloud bar sits on the music strip with a seam, never sharing an edge", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  await startReading(page);

  // The music strip publishes its own height; pretend it is 64px tall and
  // check where the read-aloud bar lands. It has to clear the strip by the
  // shared `--bar-gap` (3px) and the strip's own 0.75rem bottom offset.
  await page.waitForTimeout(400); // the entry animation slides it up ~16px
  const geometry = await page.evaluate(() => {
    const root = document.documentElement;
    root.style.setProperty("--bgm-bar-height", "64px");
    const barHeight = Number.parseFloat(getComputedStyle(root).getPropertyValue("--tts-bar-height"));
    const bar = [...document.querySelectorAll("div.fixed")].find(
      (el) => Math.abs(el.getBoundingClientRect().height - barHeight) < 1 && String(el.className).includes("z-30"),
    );
    if (!bar) return null;
    const rect = bar.getBoundingClientRect();
    const stripInset = 12; // 0.75rem
    return {
      offset: Math.round((window.innerHeight - rect.bottom) * 100) / 100,
      gap: Math.round((window.innerHeight - stripInset - 64 - rect.bottom) * 100) / 100,
    };
  });
  await page.evaluate(() => document.documentElement.style.removeProperty("--bgm-bar-height"));
  assert.ok(geometry, "the read-aloud bar was not found");
  assert.ok(geometry.gap >= 2 && geometry.gap <= 4, `the two bars should be 2-4px apart, got ${geometry.gap}px`);
  assert.ok(Math.abs(geometry.offset - 79) < 1, `bar bottom should be 12+64+3=79px from the bottom, got ${geometry.offset}px`);
});
