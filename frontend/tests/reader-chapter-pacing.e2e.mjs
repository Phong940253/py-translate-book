// The paragraph card must move at the speed of the voice.
//
// Reported bug: pressing "Đọc chương" on a long chapter, the highlight walked
// the whole chapter in about three seconds and then sat on the last paragraph
// while the TTS kept reading. Nothing was wrong with the bytes, the manifest or
// the audio: `audio.duration` for a bundle is a *guess* (an MP3 estimate taken
// from the first frame, a value that grows while a progressive stream loads,
// and a bundle is a concatenation of many small MP3s), and a wrong-but-positive
// duration divided every position by the wrong number. A three-second guess for
// a nine-minute chapter is a 180x error, so the card finished the chapter in
// 180x less time — about three seconds.
//
// These tests pin the pacing in two ways:
//
//   1. A deterministic browser-level reproducer: the media element is made to
//      report a nonsense duration and the card still has to walk the chapter at
//      the manifest's speed, one paragraph at a time.
//   2. A live check against a real book and a real bundle (`E2E_LIVE_BOOK`),
//      sampling the card and the element's own position together, so "the card
//      is where the voice is" is asserted rather than assumed.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const PARAGRAPHS = [
  "Đoạn thứ nhất của chương.",
  "Đoạn thứ hai của chương.",
  "Đoạn thứ ba của chương.",
];

/** A silent WAV of `seconds`, so the element plays for real. */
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

/** Timing for three 3-second paragraphs; bytes and samples agree. */
const META = {
  available: true,
  total: 9,
  sr: 8000,
  bytes: 144000,
  items: PARAGRAPHS.map((text, index) => ({
    i: index + 1,
    start: index * 3,
    dur: 3,
    bstart: index * 48000,
    blen: 48000,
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
  await page.route("**/api/tts/chapter-audio**", (route) => {
    if (route.request().url().includes("meta=1")) {
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(META) });
      return;
    }
    route.fulfill({ status: 200, contentType: "audio/wav", body: wav(9) });
  });
  await page.route("**/api/tts/stream**", (route) =>
    route.fulfill({ status: 200, contentType: "application/octet-stream", body: Buffer.alloc(0) }),
  );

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
    return Boolean(doc?.querySelector(".rd-tts-active"));
  }, null, { timeout: 15000 });
}

/** The paragraph index the card is on (0-based among `<p>`s). */
function activeIndex(page) {
  return page.evaluate(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    const paragraphs = Array.from(doc?.querySelectorAll("p") || []);
    return paragraphs.indexOf(doc?.querySelector(".rd-tts-active"));
  });
}

/** Replace what the media element reports as its duration. */
async function lieAboutDuration(page, seconds) {
  await page.evaluate((value) => {
    Object.defineProperty(HTMLMediaElement.prototype, "duration", {
      configurable: true,
      get: () => value,
    });
  }, seconds);
}

for (const [label, reported] of [
  ["a duration that is far too short", 0.4],
  ["a duration that is far too long", 600],
  ["a duration that is not a number", Number.NaN],
]) {
  test(`the card still keeps pace with ${label}`, async (t) => {
    const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"] });
    t.after(() => browser.close());
    const page = await openReader(browser, t);
    await startReading(page);
    // The lie must be in place before the timing loop reads it.
    await lieAboutDuration(page, reported);

    // One second in: the first paragraph is three seconds long, so a card that
    // has already moved (or finished the chapter) is not following the voice.
    await page.waitForTimeout(1000);
    assert.equal(await activeIndex(page), 0, `the card left the first paragraph after 1 s (duration ${reported})`);

    // 4 s in: the second paragraph. A card that trusts a broken duration is on
    // the last one by now — or past it.
    await page.waitForTimeout(3000);
    assert.equal(
      await activeIndex(page),
      1,
      `the card is not on the second paragraph 4 s in (duration ${reported})`,
    );

    // 1.5 s more: still the second paragraph (it ends at 6 s).
    await page.waitForTimeout(1500);
    assert.equal(await activeIndex(page), 1, `the card skipped a paragraph (duration ${reported})`);

    // And it does get to the end of the chapter, on time (9 s).
    await page.waitForTimeout(3200);
    assert.equal(await activeIndex(page), 2, `the card never reached the last paragraph (duration ${reported})`);
  });
}

test("the card advances one paragraph at a time, never in a burst", async (t) => {
  const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"] });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  await startReading(page);
  await lieAboutDuration(page, 0.4);

  // Sample the card every 100 ms for 11 s and keep the sequence of changes.
  const changes = await page.evaluate(async () => {
    const doc = document.querySelector("iframe").contentDocument;
    const paragraphs = Array.from(doc.querySelectorAll("p"));
    const out = [];
    const start = performance.now();
    let previous = -99;
    while (performance.now() - start < 11000) {
      const now = paragraphs.indexOf(doc.querySelector(".rd-tts-active"));
      if (now !== previous) {
        out.push({ at: Math.round(performance.now() - start), index: now });
        previous = now;
      }
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    return out;
  });

  const hits = changes.filter((change) => change.index >= 0);
  assert.ok(hits.length >= 3, `the card never moved: ${JSON.stringify(changes)}`);
  for (let i = 1; i < hits.length; i += 1) {
    assert.ok(hits[i].index > hits[i - 1].index, `the card went backwards: ${JSON.stringify(hits)}`);
    const gap = hits[i].at - hits[i - 1].at;
    assert.ok(gap >= 2000, `two card changes ${gap} ms apart — the card is racing: ${JSON.stringify(hits)}`);
  }
});

test("an exact timeline wins over the element's own duration", async (t) => {
  // The case that was measured on a real chapter: the browser claims 426 s for
  // a file that contains 499 s of frames (an MP3 duration is a bitrate
  // estimate). Dividing by the claim put the card ~15 paragraphs ahead on an
  // 89-paragraph chapter. When the server has counted the frames it says so,
  // and the timeline is then used as-is.
  const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"] });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  const exact = { ...META, exact: true, bytes: 0, items: META.items.map(({ bstart, blen, ...rest }) => rest) };
  await page.unroute("**/api/tts/chapter-audio**");
  await page.route("**/api/tts/chapter-audio**", (route) => {
    if (route.request().url().includes("meta=1")) {
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(exact) });
      return;
    }
    route.fulfill({ status: 200, contentType: "audio/wav", body: wav(9) });
  });
  await startReading(page);
  // A lie inside the band `total()` accepts (±60 %), so a reader that asks the
  // element would divide every position by 1.33.
  await lieAboutDuration(page, 12);

  await page.waitForTimeout(2500);
  assert.equal(await activeIndex(page), 0, "the exact timeline was not used for the first paragraph");
  await page.waitForTimeout(2000);
  assert.equal(await activeIndex(page), 1, "the exact timeline was not used 4.5 s in");
  await page.waitForTimeout(3000);
  assert.equal(await activeIndex(page), 2, "the exact timeline was not used 7.5 s in");
});

test("a byte table with no offsets cannot park the card on the last paragraph", async (t) => {
  // Reported bug: "now and then the highlight jumps straight to the bottom".
  // A manifest whose byte offsets are all zero passes a "is it non-decreasing"
  // check, sums to the right total, and resolves *every* position to the last
  // paragraph. The table has to be strictly increasing or it is not usable.
  const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"] });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  const flat = {
    ...META,
    items: META.items.map((item) => ({ ...item, bstart: 0 })),
  };
  await page.unroute("**/api/tts/chapter-audio**");
  await page.route("**/api/tts/chapter-audio**", (route) => {
    if (route.request().url().includes("meta=1")) {
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(flat) });
      return;
    }
    route.fulfill({ status: 200, contentType: "audio/wav", body: wav(9) });
  });
  await startReading(page);

  await page.waitForTimeout(800);
  assert.equal(await activeIndex(page), 0, "the card jumped off the first paragraph");
  await page.waitForTimeout(1500);
  assert.equal(await activeIndex(page), 0, "the card jumped down the chapter");
});

test("a byte table that disagrees with the audio cannot teleport the card", async (t) => {
  // Six paragraphs, so a jump to the bottom is far from where the voice is. The
  // table claims almost all of the file belongs to the last paragraph, which
  // resolves every early position to it — the "jumps straight to the bottom"
  // report. The runner must distrust a jump no tick could have covered.
  const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"] });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  const SIX = ["Đoạn 1.", "Đoạn 2.", "Đoạn 3.", "Đoạn 4.", "Đoạn 5.", "Đoạn 6."];
  const skewed = {
    available: true,
    total: 18,
    sr: 8000,
    bytes: 143000,
    items: SIX.map((text, index) => ({
      i: index + 1,
      start: index * 3,
      dur: 3,
      bstart: index < 5 ? index * 1000 : 4000,
      blen: index < 5 ? 1000 : 138000,
      parts: [[0, text.length, 3 * 8000]],
    })),
  };
  await page.unroute("**/api/reader/doc**");
  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/html",
      body: `<html><body class="rd"><h2>Chương 1</h2>${SIX.map((p) => `<p>${p}</p>`).join("")}</body></html>`,
    }),
  );
  await page.unroute("**/api/reader/chapter**");
  await page.route("**/api/reader/chapter**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        n: 1,
        title: "Chương 1",
        items: [
          { i: 0, type: "h2", text: "Chương 1" },
          ...SIX.map((text, index) => ({ i: index + 1, type: "p", text })),
        ],
        chars: 200,
      }),
    }),
  );
  await page.unroute("**/api/tts/chapter-audio**");
  await page.route("**/api/tts/chapter-audio**", (route) => {
    if (route.request().url().includes("meta=1")) {
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(skewed) });
      return;
    }
    route.fulfill({ status: 200, contentType: "audio/wav", body: wav(18) });
  });

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  await startReading(page);

  await page.waitForTimeout(1000);
  assert.equal(await activeIndex(page), 0, "the card teleported down the chapter within a second");
  await page.waitForTimeout(3000);
  assert.equal(await activeIndex(page), 1, "the card is not on the second paragraph 4 s in");
});

// A live chapter from the real library, when one is named. The bundle is
// minutes long, so a card that finishes it quickly is unmistakable.
const liveBook = process.env.E2E_LIVE_BOOK;
const liveChapter = process.env.E2E_LIVE_CHAPTER || "1";
test("a real chapter is walked at the speed of its audio", { skip: !liveBook }, async (t) => {
  const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"] });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1100, height: 900 } });
  await page.goto(`${baseUrl}read?path=${encodeURIComponent(liveBook)}&n=${liveChapter}`, {
    waitUntil: "domcontentloaded",
  });
  await page.waitForSelector("iframe");
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  await page.waitForTimeout(1500);
  await startReading(page);

  const out = await page.evaluate(async () => {
    const doc = document.querySelector("iframe").contentDocument;
    const paragraphs = Array.from(doc.querySelectorAll("p"));
    const out = [];
    const start = performance.now();
    while (performance.now() - start < 20000) {
      out.push({
        at: Math.round(performance.now() - start),
        index: paragraphs.indexOf(doc.querySelector(".rd-tts-active")),
        total: paragraphs.length,
      });
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
    return out;
  });

  // The class is removed and re-added as the card moves, so a sample can land
  // between the two and see nothing; only real positions count.
  const seen = out
    .filter((sample) => sample.index >= 0)
    .filter((sample, i, all) => i === 0 || sample.index !== all[i - 1].index);
  const first = seen[0];
  assert.equal(first.index, 0, `the card did not start on the first paragraph: ${JSON.stringify(first)}`);
  assert.ok(seen.length >= 2, "the card never moved in 20 s — the highlight is stuck");
  assert.ok(
    seen[seen.length - 1].index < first.total - 1,
    "the card reached the last paragraph of the chapter in 20 s — it is racing",
  );
  const last = seen[seen.length - 1];
  assert.ok(
    last.at > 4000,
    `the card crossed the chapter quickly: ${JSON.stringify(seen.slice(0, 5))}`,
  );
});
