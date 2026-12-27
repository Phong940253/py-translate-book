// A chapter that has been pre-rendered is played as ONE cached MP3 through
// `/api/tts/chapter-audio`, not as a blob per sentence. That is the difference
// between "audio survives the screen going off" and "audio dies after five
// minutes": a single continuous source keeps the media element audible, so the
// browser never gets a gap to freeze the page in.
//
// This test also pins the mapping from `currentTime` to the paragraph card: the
// manifest's `start`/`dur` values are in *estimated* seconds, so the reader
// rescales them by the duration the element reports.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const PARAGRAPHS = [
  "Đoạn thứ nhất của chương.",
  "Đoạn thứ hai của chương.",
  "Đoạn thứ ba của chương.",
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

/** Paragraph timing as `/api/tts/chapter-audio?meta=1` returns it. */
const META = {
  available: true,
  total: 9,
  sr: 8000,
  bytes: 144000,
  items: PARAGRAPHS.map((text, index) => ({
    i: index + 1,
    start: index * 3,
    dur: 3,
    parts: [[0, text.length, 3 * 8000]],
  })),
};

async function openReader(browser, t) {
  const context = await browser.newContext({
    viewport: { width: 1100, height: 800 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();
  const requests = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/tts/chapter-audio")) requests.push(request.url());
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
  // The bundle endpoint: timing JSON for `meta=1`, a decodable WAV for the
  // media request (a real one answers MP3; the element does not care).
  //
  // `from=<item>` is a different *file*, starting at that paragraph, exactly
  // like the server: "read from here" is a slice, not a seek, so the timing is
  // rebased and the audio really begins there.
  await page.route("**/api/tts/chapter-audio**", (route) => {
    const url = new URL(route.request().url());
    const from = Number(url.searchParams.get("from") || 0);
    const items = META.items.filter((item) => item.i >= from);
    if (url.searchParams.get("meta")) {
      let clock = 0;
      const sliced = items.map((item) => {
        const out = { ...item, start: clock };
        clock += item.dur;
        return out;
      });
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ...META, total: clock, items: sliced }),
      });
      return;
    }
    route.fulfill({
      status: 200,
      contentType: "audio/wav",
      body: wav(Math.max(0.5, items.length * 3)),
    });
  });
  // The sentence stream must NOT be used while a bundle exists.
  await page.route("**/api/tts/stream**", (route) => {
    requests.push("STREAM");
    route.fulfill({ status: 200, contentType: "application/octet-stream", body: Buffer.alloc(0) });
  });

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  return { page, requests };
}

async function startReading(page) {
  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.waitForSelector('[role="dialog"]');
  await page.locator('[role="dialog"]').last().getByRole("button", { name: "Đọc chương" }).click();
  // The panel is a side sheet: leaving it open covers the selection toolbar.
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return Boolean(doc?.querySelector(".rd-tts-active"));
  }, null, { timeout: 15000 });
}

test("a cached chapter plays as one audio source, and the card follows it", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  await startReading(page);

  assert.ok(requests.some((url) => url.includes("meta=1")), "timing is fetched before playing");
  assert.ok(
    requests.some((url) => !url.includes("meta=1")),
    "the whole cached chapter is requested as one media source",
  );
  assert.ok(!requests.includes("STREAM"), "no sentence stream while a bundle exists");

  // The card is on the first paragraph, then follows currentTime into the
  // second one — the timing came from the manifest, not from streamed frames.
  const activeText = () =>
    page.evaluate(() => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return (doc?.querySelector(".rd-tts-active")?.textContent || "").slice(0, 20);
    });
  assert.equal(await activeText(), PARAGRAPHS[0].slice(0, 20), "starts on the first paragraph");

  // The element is not in the DOM (it is created with `new Audio()`), so the
  // card has to arrive on its own: the synthetic chapter is 9 s long and the
  // second paragraph starts at 3 s.
  await page.waitForFunction(
    (expected) => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return (doc?.querySelector(".rd-tts-active")?.textContent || "").startsWith(expected);
    },
    PARAGRAPHS[1].slice(0, 20),
    { timeout: 15000 },
  );
});

test("\"Đoạn sau\" plays the next paragraph even when the bundle stops short", async (t) => {
  // Reported: pressing "Đoạn sau" sometimes threw the highlight straight to the
  // bottom of the chapter instead of the next paragraph. A chapter bundle only
  // covers the paragraphs the pre-render reached; when the next paragraph is not
  // in it, both the server and the player clamp to the nearest cached paragraph,
  // and past the last one that is the chapter's end. The reader must play the
  // paragraph that was asked for (the sentence stream synthesizes it) instead of
  // jumping to the end of the chapter.
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  // The harness only records bundle URLs; which path spoke is the point here.
  const all = [];
  page.on("request", (request) => all.push(request.url()));
  // A bundle that stops short: from the second paragraph on, the cache only has
  // the last one — the shape `items[-1:]` produces on the server.
  await page.unroute("**/api/tts/chapter-audio**");
  await page.route("**/api/tts/chapter-audio**", (route) => {
    const url = new URL(route.request().url());
    const from = Number(url.searchParams.get("from") || 0);
    const served = from >= 2 ? [META.items[META.items.length - 1]] : META.items;
    if (url.searchParams.get("meta")) {
      let clock = 0;
      const items = served.map((item) => {
        const out = { ...item, start: clock };
        clock += item.dur;
        return out;
      });
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ...META, total: clock, items }),
      });
      return;
    }
    route.fulfill({ status: 200, contentType: "audio/wav", body: wav(Math.max(0.5, served.length * 3)) });
  });
  await startReading(page);

  const activeText = () =>
    page.evaluate(() => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return (doc?.querySelector(".rd-tts-active")?.textContent || "").slice(0, 20);
    });
  assert.equal(await activeText(), PARAGRAPHS[0].slice(0, 20), "starts on the first paragraph");

  await page.getByRole("button", { name: "Đoạn sau" }).first().click();
  // The card must land on paragraph 2 — not on the last one the bundle has.
  await page.waitForFunction(
    (expected) => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return (doc?.querySelector(".rd-tts-active")?.textContent || "").startsWith(expected);
    },
    PARAGRAPHS[1].slice(0, 20),
    { timeout: 15000 },
  );
  assert.notEqual(await activeText(), PARAGRAPHS[2].slice(0, 20), "the card jumped to the last paragraph");
  assert.ok(
    all.some((url) => url.includes("/api/tts/stream")),
    "the paragraph the bundle does not hold is spoken by the sentence stream",
  );
  assert.ok(
    !requests.some((url) => String(url).includes("chapter-audio") && !String(url).includes("meta=1")
      && String(url).includes("from=2")),
    "the clamped slice must not be played",
  );
});

test("the card follows the audio, not the manifest's estimate", async (t) => {
  // A stale manifest row is the reason a highlight can run ahead of the voice
  // and stop before the chapter does: the sample counts are estimates, the MP3
  // lengths are not. Here the manifest claims three equal 3 s paragraphs while
  // the file is really 1 s + 4 s + 4 s, so the byte boundaries and the sample
  // boundaries disagree by seconds.
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);
  const skew = {
    available: true,
    total: 9,
    sr: 8000,
    bytes: 144000,
    items: [
      { i: 1, start: 0, dur: 3, bstart: 0, blen: 16000, parts: [[0, 20, 3 * 8000]] },
      { i: 2, start: 3, dur: 3, bstart: 16000, blen: 64000, parts: [[0, 20, 3 * 8000]] },
      { i: 3, start: 6, dur: 3, bstart: 80000, blen: 64000, parts: [[0, 20, 3 * 8000]] },
    ],
  };
  await page.unroute("**/api/tts/chapter-audio**");
  await page.route("**/api/tts/chapter-audio**", (route) => {
    if (route.request().url().includes("meta=1")) {
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(skew) });
      return;
    }
    route.fulfill({ status: 200, contentType: "audio/wav", body: wav(9) });
  });
  await startReading(page);
  const activeText = () =>
    page.evaluate(() => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return (doc?.querySelector(".rd-tts-active")?.textContent || "").slice(0, 20);
    });
  // 2.2 s in, the voice is well past the first (1 s) paragraph; the sample
  // timeline would still be inside it (it ends at 3 s).
  await page.waitForTimeout(2200);
  assert.equal(await activeText(), PARAGRAPHS[1].slice(0, 20), "the card is still on the first paragraph");
});

test("a chapter with no bundle falls back to the sentence stream", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  // Answer 409 for the timing: this chapter was never pre-rendered.
  await page.unroute("**/api/tts/chapter-audio**");
  await page.route("**/api/tts/chapter-audio**", (route) =>
    route.fulfill({
      status: 409,
      contentType: "application/json",
      body: JSON.stringify({ available: false, reason: "partial", missing: [2] }),
    }),
  );
  // The stream is stubbed empty, so nothing actually plays here — wait for the
  // request itself instead of for a highlight that may never move.
  const streamed = page.waitForRequest("**/api/tts/stream**", { timeout: 20000 });
  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.waitForSelector('[role="dialog"]');
  await page.locator('[role="dialog"]').last().getByRole("button", { name: "Đọc chương" }).click();
  await streamed;
  // One probe per chapter+voice (the first one can run before the voice list
  // arrives, so two distinct URLs are fine — a repeat of the same one is not).
  const probes = requests.filter((url) => url.includes("meta=1"));
  assert.equal(new Set(probes).size, probes.length, "the timing probe is repeated for the same chapter");
  for (let i = 0; i < 100 && !requests.includes("STREAM"); i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  assert.ok(requests.includes("STREAM"), "the sentence stream takes over");
});

test("stopping during a bundled chapter does not advance it", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);
  await startReading(page);

  // The synthetic chapter is 9 s long; stop after a moment and then wait past
  // the point where it would have ended. Resolving a pending play as "ended"
  // is the bug that made every stop jump one chapter forward.
  // `exact`: the name is also the tail of "Tạm dừng đọc".
  await page.getByRole("button", { name: "Dừng đọc", exact: true }).click();
  await page.waitForTimeout(10_000);
  assert.match(page.url(), /[?&]n=1(&|$)/, `the reader moved to another chapter: ${page.url()}`);
});

test("pausing before the sound starts pauses, and resuming continues", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  // Hold play() open, as a slow device does: the pause always lands in the gap.
  await page.evaluate(() => {
    const native = HTMLMediaElement.prototype.play;
    let held = false;
    HTMLMediaElement.prototype.play = function play(...args) {
      if (held) return native.apply(this, args);
      held = true;
      return new Promise((_, reject) => {
        this.addEventListener("pause-pressed", () => reject(new DOMException("x", "AbortError")), { once: true });
        const pause = this.pause.bind(this);
        this.pause = () => { delete this.pause; pause(); this.dispatchEvent(new Event("pause-pressed")); };
      });
    };
  });
  await startReading(page);
  await page.getByRole("button", { name: "Tạm dừng đọc" }).click();
  await page.waitForTimeout(3000);
  assert.ok(!requests.includes("STREAM"), "a paused reader must not start the sentence stream");
  assert.match(page.url(), /[?&]n=1(&|$)/);
  await page.getByRole("button", { name: "Tiếp tục đọc" }).click();
  await page.getByRole("button", { name: "Tạm dừng đọc" }).waitFor({ timeout: 5000 });
  assert.ok(!requests.includes("STREAM"), "resuming plays the same file");
});

/** Select a few characters inside one paragraph of the reader iframe. */
async function selectParagraph(page, index) {
  await page.evaluate((which) => {
    const doc = document.querySelector("iframe").contentDocument;
    const paragraph = doc.querySelectorAll("p")[which];
    const walker = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT);
    const node = walker.nextNode();
    const range = doc.createRange();
    range.setStart(node, 4);
    range.setEnd(node, Math.max(6, node.length - 4));
    const selection = doc.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    doc.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  }, index);
  await page.waitForFunction(() => Boolean(document.querySelector('button[aria-label="Đọc từ đây"]')), null, {
    timeout: 10000,
  });
  // The toolbar slides up (180 ms, opacity 0 → 1); clicking mid-animation is
  // refused by Playwright and would be a mis-click for a user too.
  await page.waitForTimeout(400);
}

test("\"Đọc từ đây\" starts at that paragraph, not at the top of the chapter", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);

  // Third paragraph: 3 s per paragraph in the synthetic bundle, so a playback
  // from the top would put the card on the first paragraph within a second.
  await selectParagraph(page, 2);
  await page.getByRole("button", { name: "Đọc từ đây" }).click();
  await page.waitForFunction(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return Boolean(doc?.querySelector(".rd-tts-active"));
  }, null, { timeout: 15000 });

  // The request itself is the fix: the file begins at item 3 (the third
  // paragraph), so there is no seek that could be dropped.
  assert.ok(
    requests.some((url) => url.includes("from=3") && !url.includes("meta=1")),
    `the media request does not start at the clicked paragraph: ${requests.join(" ")}`,
  );

  const activeText = () =>
    page.evaluate(() => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return (doc?.querySelector(".rd-tts-active")?.textContent || "").slice(0, 20);
    });
  assert.equal(await activeText(), PARAGRAPHS[2].slice(0, 20), "the card is not on the selected paragraph");
  // Staying there is the real check: a dropped seek snaps back to paragraph 1
  // as soon as the first timeupdate arrives.
  await page.waitForTimeout(1500);
  assert.equal(await activeText(), PARAGRAPHS[2].slice(0, 20), "playback restarted from the top of the chapter");
});

test("\"Đọc từ đây\" after the chapter is already playing starts at the paragraph", async (t) => {
  // The first version seeked as soon as `readyState` looked ready, which is
  // stale while the previous chapter's media is still in the element: the seek
  // was applied to nothing and playback started at the top.
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  await startReading(page);
  await page.waitForTimeout(600);

  await selectParagraph(page, 2);
  await page.getByRole("button", { name: "Đọc từ đây" }).click();
  await page.waitForTimeout(1500);
  assert.ok(
    requests.some((url) => url.includes("from=3") && !url.includes("meta=1")),
    `the second play did not ask for a slice at the clicked paragraph: ${requests.join(" ")}`,
  );
  const activeText = () =>
    page.evaluate(() => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return (doc?.querySelector(".rd-tts-active")?.textContent || "").slice(0, 20);
    });
  assert.equal(await activeText(), PARAGRAPHS[2].slice(0, 20), "the card is on the first paragraph, not the clicked one");
});
