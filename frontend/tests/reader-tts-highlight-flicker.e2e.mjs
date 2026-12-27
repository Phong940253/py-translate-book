// One voice, one highlight.
//
// Reported bug (APK, read aloud): the segment highlight no longer jumped around
// the chapter, but its background blinked on and off — "lúc hiện lúc không".
//
// Two different players paint that highlight: the sentence-per-blob path
// (`playBlob`) listens to `timeupdate` and paints *its* sentence, and the
// bundle path runs a frame pump that paints *its* paragraph. A blob whose
// promise is abandoned — the reader paused long enough for the phone to drop
// the media resource and then pressed play, or a media-session action started a
// new session — keeps its listener forever: `ended` never arrives for a source
// that is no longer loaded, and `stop()` only releases the *current* one. Both
// painters then run on every tick, alternating between an old sentence and the
// new one: the highlight flickers.
//
// The test drives the streaming path (a blob per sentence), pauses, drops the
// media resource the way a phone does, resumes, and then insists that the
// highlighted text never goes back to a sentence it has already left.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

// Two paragraphs, two sentences each. The offsets in the frames below are the
// character ranges inside each paragraph.
const PARAGRAPHS = [
  "Câu đầu của đoạn một. Câu sau của đoạn một.",
  "Câu đầu của đoạn hai. Câu sau của đoạn hai.",
];

/** A silent WAV of `seconds` (8 kHz mono), so the element plays for real. */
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

/** Sentence ranges of a paragraph: split on ". " and keep the offsets. */
function sentences(text) {
  const spans = [];
  let start = 0;
  while (start < text.length) {
    const dot = text.indexOf(". ", start);
    const end = dot === -1 ? text.length : dot + 1;
    spans.push([start, end]);
    start = dot === -1 ? text.length : dot + 2;
  }
  return spans;
}

/** The wire format `/api/tts/stream` speaks: len | header json | len | wav. */
function frame(span, seconds) {
  const header = Buffer.from(JSON.stringify({ s: span[0], e: span[1] }), "utf8");
  const audio = wav(seconds);
  const head = Buffer.alloc(4);
  head.writeUInt32BE(header.length, 0);
  const size = Buffer.alloc(4);
  size.writeUInt32BE(audio.length, 0);
  return Buffer.concat([head, header, size, audio]);
}

async function openReader(browser, t) {
  const context = await browser.newContext({
    viewport: { width: 1100, height: 800 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();
  // The reader builds its element with `new Audio()`, which never enters the
  // DOM: keep a handle so the test can drop the media resource like a phone.
  await page.addInitScript(() => {
    window.__audios = [];
    const Real = window.Audio;
    window.Audio = function (...args) {
      const element = new Real(...args);
      window.__audios.push(element);
      return element;
    };
    window.Audio.prototype = Real.prototype;
  });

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
      // One chapter: every chapter here has the same text, so reading on into a
      // second one would look like the highlight coming back.
      body: JSON.stringify({ title: "Sách thử", author: "ai đó", total: 1, chapters: [], path: "test.epub" }),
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
  // No warm bundle: this chapter takes the streaming path, one blob per
  // sentence — the path that leaves listeners behind.
  await page.route("**/api/tts/chapter-audio**", (route) =>
    route.fulfill({ status: 409, contentType: "application/json", body: JSON.stringify({ available: false }) }),
  );
  await page.route("**/api/tts/stream**", (route) => {
    const body = route.request().postDataJSON();
    const text = String(body?.text || "");
    const spans = sentences(text);
    const audio = Buffer.concat(spans.map((span) => frame(span, 1.4)));
    route.fulfill({ status: 200, contentType: "application/octet-stream", body: audio });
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
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return Boolean(doc?.querySelector(".rd-tts-sent"));
  }, null, { timeout: 20000 });
}

/** Sentence texts of the highlight, sampled every frame for `ms`. */
async function sampleHighlight(page, ms) {
  return page.evaluate(async (duration) => {
    const texts = [];
    const start = performance.now();
    await new Promise((resolve) => {
      const tick = () => {
        const doc = document.querySelector("iframe")?.contentDocument;
        const mark = doc?.querySelector(".rd-tts-sent");
        texts.push(mark ? mark.textContent.trim() : "");
        if (performance.now() - start < duration) requestAnimationFrame(tick);
        else resolve();
      };
      requestAnimationFrame(tick);
    });
    return texts;
  }, ms);
}

/** Runs of identical values: a highlight that keeps coming back has >1 run. */
function runs(texts) {
  const out = [];
  for (const text of texts) {
    const last = out[out.length - 1];
    if (!last || last.text !== text) out.push({ text, count: 1 });
    else last.count += 1;
  }
  return out;
}

test("a pause that drops the media resource does not leave a second painter", async (t) => {
  const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"] });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  await startReading(page);

  // Let one sentence play, then pause from the bar.
  await page.waitForTimeout(900);
  await page.getByRole("button", { name: "Tạm dừng đọc" }).click();
  await page.waitForTimeout(200);

  // The phone releases the media resource of an element that sits idle long
  // enough. `emptied` is the warning; the element will report 0 from now on.
  await page.evaluate(() => {
    for (const element of window.__audios || []) {
      element.pause();
      element.removeAttribute("src");
      element.load();
    }
  });
  await page.waitForTimeout(200);

  // "Tiếp tục": a new session starts from the paragraph being read. The blob
  // that was paused here is abandoned — its listener must not survive.
  await page.getByRole("button", { name: "Tiếp tục đọc" }).click();
  await page.waitForTimeout(600);

  const texts = await sampleHighlight(page, 6000);
  const visible = texts.filter(Boolean);
  assert.ok(visible.length > 0, "nothing was highlighted after resuming");

  const groups = runs(visible).filter((group) => group.text);
  const distinct = new Set(groups.map((group) => group.text));
  assert.ok(distinct.size >= 2, `the highlight never moved (saw ${[...distinct].join(" / ")})`);

  // A painter that was left behind paints its own sentence again and again:
  // the same text shows up in two separate runs with another one between.
  const seen = new Map();
  for (const [index, group] of groups.entries()) {
    const before = seen.get(group.text);
    if (before != null) {
      assert.fail(
        `the highlight came back to "${group.text}" (run ${before} and run ${index}); ` +
        `a second painter is still alive: ${groups.map((g) => g.text).join(" → ")}`,
      );
    }
    seen.set(group.text, index);
  }
});

// The second way the same highlight blinks: it is cleared and then nothing is
// painted in its place.
//
// `parts` offsets come from the cached bundle, and a bundle is keyed by chapter
// *number*, not by text. Re-translate a chapter (or rebuild the EPUB) and the
// saved offsets can point past the end of the paragraph: `rangeForSpan` answers
// null. The old code had already cleared the mark by then, so the sentence lost
// its background until the next part happened to be paintable — on screen, a
// highlight that flashes off and on.
test("a sentence that cannot be painted keeps the previous highlight", async (t) => {
  const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"] });
  t.after(() => browser.close());
  const page = await openReader(browser, t);

  // Bundle path, two paragraphs, and the second one's offsets are stale.
  await page.route("**/api/tts/chapter-audio**", (route) => {
    if (route.request().url().includes("meta=1")) {
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          available: true,
          exact: true,
          total: 2.8,
          sr: 8000,
          bytes: 44800,
          items: [
            { i: 1, start: 0, dur: 1.4, bstart: 0, blen: 22400, parts: [[0, 12, 11200]] },
            // Offsets far past the end of "Câu đầu của đoạn hai…": no range.
            { i: 2, start: 1.4, dur: 1.4, bstart: 22400, blen: 22400, parts: [[900, 920, 11200]] },
          ],
        }),
      });
      return;
    }
    route.fulfill({
      status: 200,
      contentType: "audio/wav",
      body: wav(2.8),
      headers: { "Accept-Ranges": "bytes" },
    });
  });

  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.waitForSelector('[role="dialog"]');
  await page.locator('[role="dialog"]').last().getByRole("button", { name: "Đọc chương" }).click();
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return Boolean(doc?.querySelector(".rd-tts-sent"));
  }, null, { timeout: 20000 });

  const first = await page.evaluate(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return doc?.querySelector(".rd-tts-sent")?.textContent?.trim() || "";
  });
  assert.ok(first, "the first sentence was never highlighted");

  // Wait for the card to reach the paragraph whose offsets are stale, then look
  // at the sentence highlight: losing it there is the blink the reader reported.
  const seen = await page.evaluate(async () => {
    const end = performance.now() + 9000;
    while (performance.now() < end) {
      const doc = document.querySelector("iframe")?.contentDocument;
      const paragraphs = Array.from(doc?.querySelectorAll("p") || []);
      const card = doc?.querySelector(".rd-tts-active");
      if (card && paragraphs.indexOf(card) === 1) {
        const mark = doc?.querySelector(".rd-tts-sent");
        return { reached: true, mark: mark ? mark.textContent.trim() : "" };
      }
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }
    return { reached: false, mark: "" };
  });
  assert.ok(seen.reached, "the card never reached the second paragraph");
  assert.ok(
    seen.mark,
    `the sentence highlight vanished when the card reached an unpaintable paragraph (was "${first}")`,
  );
});
