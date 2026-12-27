// "Tạm dừng → chờ → tiếp tục" must continue where it stopped. Two things used
// to break that:
//
//  1. a pause long enough for the browser to drop the media resource comes back
//     with `currentTime` at 0, so `play()` restarted the chapter from its first
//     second while the paragraph card simply followed along;
//  2. anything that tore the session down *while it was paused* (the OS media
//     session "stop" action, a sync jump) left the play button starting at the
//     chapter's first paragraph again, because `stop()` clears the current item;
//  3. a phone (Android Chrome after ~30 s idle, iOS under memory pressure)
//     releases the media resource and then *ignores* the write back into
//     `currentTime` — no error, no seek — so the chapter played from its first
//     second again while the card sat still. The seek is now verified, and a
//     lost one is repaired by asking for a file that starts at the paragraph.
//
// The reader pressed "play", not "read the chapter from the top".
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
  exact: true,
  total: 9,
  sr: 8000,
  bytes: 144000,
  // Three sentences per paragraph, so "resume mid-paragraph" has somewhere to
  // seek to: each piece is one second of the paragraph's three.
  items: PARAGRAPHS.map((text, index) => ({
    i: index + 1,
    start: index * 3,
    dur: 3,
    parts: [0, 1, 2].map((piece) => [
      Math.floor((piece * text.length) / 3),
      Math.floor(((piece + 1) * text.length) / 3),
      8000,
    ]),
  })),
};

async function openReader(browser, t, savedState = {}) {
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

  // Stand in for a browser that drops an idle media resource: while the element
  // sits paused, its playhead goes back to 0, so `play()` would restart the
  // chapter. The app has to notice and restore the position before it plays.
  await page.addInitScript(() => {
    const play = HTMLMediaElement.prototype.play;
    const pause = HTMLMediaElement.prototype.pause;
    window.__playFrom = [];
    window.__dropPlayhead = false;
    window.__refuseSeek = false;
    window.__releaseOnPause = false;
    HTMLMediaElement.prototype.pause = function (...args) {
      const wasPlaying = !this.paused;
      const result = pause.apply(this, args);
      if (wasPlaying && window.__dropPlayhead) {
        setTimeout(() => {
          if (this.paused) {
            try {
              this.currentTime = 0;
            } catch {
              // ignore: the point is to simulate the loss
            }
            if (window.__releaseOnPause) {
              // A long enough pause releases the resource outright: the element
              // fires `emptied` and the next play() has no playhead at all.
              this.removeAttribute("src");
              this.load();
              // A released resource also reports a zero playhead to whoever is
              // listening, which is what walked the paragraph card backwards.
              this.dispatchEvent(new Event("timeupdate"));
              this.dispatchEvent(new Event("durationchange"));
            }
            if (window.__refuseSeek) {
              // Android Chrome comes back non-seekable and swallows the write
              // without an error: the element keeps playing from 0.
              const proto = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "currentTime");
              Object.defineProperty(this, "currentTime", {
                configurable: true,
                get: () => proto.get.call(this),
                set: () => undefined,
              });
            }
          }
        }, 400);
      }
      return result;
    };
    HTMLMediaElement.prototype.play = function (...args) {
      window.__playFrom.push(Math.round(this.currentTime * 100) / 100);
      return play.apply(this, args);
    };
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
  const puts = [];
  await page.route("**/api/reader/state**", async (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON();
      if (body?.state) puts.push(body.state);
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ settings: {}, ...savedState }),
    });
  });
  for (const pattern of [
    "**/api/reader/annotations**", "**/api/reader/toc**",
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
    // Byte ranges matter: the reader restores the playhead of a long pause by
    // seeking, and a mock that cannot seek would silently clamp it to 0.
    const body = wav(Math.max(0.5, items.length * 3));
    const range = route.request().headers().range;
    if (range) {
      const match = /bytes=(\d+)-(\d*)/.exec(range);
      const start = Number(match[1]);
      const end = match[2] ? Number(match[2]) : body.length - 1;
      route.fulfill({
        status: 206,
        headers: {
          "Accept-Ranges": "bytes",
          "Content-Range": `bytes ${start}-${end}/${body.length}`,
          "Content-Length": String(end - start + 1),
        },
        contentType: "audio/wav",
        body: body.subarray(start, end + 1),
      });
      return;
    }
    route.fulfill({ status: 200, headers: { "Accept-Ranges": "bytes" }, contentType: "audio/wav", body });
  });
  await page.route("**/api/tts/stream**", (route) =>
    route.fulfill({ status: 200, contentType: "application/octet-stream", body: Buffer.alloc(0) }),
  );

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  return { page, requests, puts };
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

const cardText = (page) =>
  page.evaluate(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return (doc?.querySelector(".rd-tts-active")?.textContent || "").slice(0, 20);
  });

const waitForCard = (page, expected) =>
  page.waitForFunction(
    (want) => {
      const doc = document.querySelector("iframe")?.contentDocument;
      return (doc?.querySelector(".rd-tts-active")?.textContent || "").startsWith(want);
    },
    expected,
    { timeout: 20000 },
  );

test("resuming after a pause continues where it stopped", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);
  await startReading(page);

  // Let it get into the second paragraph (3 s in) and pause there.
  await waitForCard(page, PARAGRAPHS[1].slice(0, 20));
  // The browser drops the resource while it sits paused: the playhead is gone.
  await page.evaluate(() => { window.__dropPlayhead = true; });
  await page.getByLabel("Tạm dừng đọc").first().click();
  await page.waitForTimeout(1200);
  assert.equal(await cardText(page), PARAGRAPHS[1].slice(0, 20), "the pause kept the card where it was");
  await page.evaluate(() => { window.__playFrom = []; });
  await page.getByLabel("Tiếp tục đọc").first().click();
  await page.waitForTimeout(1200);

  const from = await page.evaluate(() => window.__playFrom[0]);
  assert.ok(from != null, "the element was asked to play");
  assert.ok(
    from >= 2.5,
    `resume restarted the chapter from the beginning (played from ${from}s, expected ≈3s)`,
  );
  assert.equal(await cardText(page), PARAGRAPHS[1].slice(0, 20), "the card is still on the paused paragraph");
});

test("playing again after the session was stopped continues at the same paragraph", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  await startReading(page);
  await waitForCard(page, PARAGRAPHS[1].slice(0, 20));

  // Something tore the session down while it was paused (the OS media-session
  // "stop", a device-sync jump): the paragraph is no longer "current".
  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.waitForSelector('[role="dialog"]');
  await page.locator('[role="dialog"]').last().getByLabel("Dừng", { exact: true }).click();
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);

  // The panel's main button offers "Tiếp tục" instead of "Đọc chương": it knows
  // where to pick up.
  requests.length = 0;
  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.waitForSelector('[role="dialog"]');
  const primary = page.locator('[role="dialog"]').last().getByRole("button", { name: "Tiếp tục", exact: true });
  assert.equal(await primary.count(), 1, "the button does not offer to continue");
  await primary.click();
  await page.keyboard.press("Escape");
  await page.waitForTimeout(2500);

  const bundle = requests.filter((url) => !url.includes("meta=1"));
  assert.ok(bundle.length > 0, "the cached chapter is played again");
  const from = Number((bundle[0].match(/[?&]from=(\d+)/) || [])[1]);
  assert.ok(from >= 2, `play restarted at the chapter's first paragraph (from=${from})`);
});

test("a phone that refuses the seek still continues at the paused paragraph", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  await startReading(page);
  await waitForCard(page, PARAGRAPHS[1].slice(0, 20));

  // Pause, then let the phone drop the resource (Android Chrome ~30 s) and
  // refuse to write the playhead back: the seek in `resume()` is silently lost,
  // which used to play the chapter over from its first second.
  await page.evaluate(() => {
    window.__dropPlayhead = true;
    window.__refuseSeek = true;
  });
  await page.getByLabel("Tạm dừng đọc").first().click();
  await page.waitForTimeout(1200);

  requests.length = 0;
  await page.evaluate(() => { window.__playFrom = []; });
  await page.getByLabel("Tiếp tục đọc").first().click();

  // The restart is noticed within the grace window, and the repair asks the
  // server for a file that starts at paragraph 2 instead of seeking.
  await page.waitForFunction(
    () => window.__playFrom.length >= 2,
    null,
    { timeout: 15000 },
  );
  const first = await page.evaluate(() => window.__playFrom[0]);
  assert.ok(first < 1, `the mock played from the file's start (${first}s), so the seek was refused`);

  const bundles = requests.filter((url) => !url.includes("meta=1"));
  const from = Number((bundles[bundles.length - 1].match(/[?&]from=(\d+)/) || [])[1]);
  assert.equal(from, 2, `the repair did not ask for paragraph 2 (asked for ${from}): ${bundles.join(" ")}`);
  assert.equal(await cardText(page), PARAGRAPHS[1].slice(0, 20), "the card is still on the paused paragraph");
});

// A pause long enough that the browser releases the media resource (Android Chrome
// after ~30 s, iOS under memory pressure) while the lock-screen card is still
// showing the book: the element fires `emptied`, `currentTime` is 0, and the card
// used to walk back to an earlier paragraph — so "tiếp tục" continued from there
// instead of from the paragraph the reader paused on.
test("a pause long enough to release the resource resumes at the paused paragraph", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  await startReading(page);
  await waitForCard(page, PARAGRAPHS[1].slice(0, 20));

  await page.evaluate(() => {
    window.__dropPlayhead = true;
    window.__releaseOnPause = true;
  });
  await page.getByLabel("Tạm dừng đọc").first().click();
  await page.waitForTimeout(1500);
  assert.equal(await cardText(page), PARAGRAPHS[1].slice(0, 20), "the card must not move while paused");

  requests.length = 0;
  await page.getByLabel("Tiếp tục đọc").first().click();
  await page.waitForTimeout(2500);

  const asked = requests
    .filter((url) => !url.includes("meta=1"))
    .map((url) => Number((url.match(/[?&]from=(\d+)/) || [])[1]))
    .filter((n) => Number.isFinite(n));
  assert.ok(
    asked.includes(2),
    `resume did not ask for the paused paragraph (asked for from=${asked.join(", ") || "nothing"})`,
  );
  assert.ok(!asked.includes(0) && !asked.includes(1), `resume restarted earlier (from=${asked.join(", ")})`);
  await waitForCard(page, PARAGRAPHS[1].slice(0, 20));
});

test("the voice resumes on the sentence, not at the paragraph's first word", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  // The reader stopped two sentences into the first paragraph.
  const { page, requests } = await openReader(browser, t, {
    pos: { v: 2, ch: 1, item: 1, part: 2, listening: true },
  });

  await page.waitForFunction(() => window.__playFrom.length > 0, null, { timeout: 20000 });
  const resumeAt = await page.evaluate(() => window.__playFrom[0]);
  assert.ok(
    resumeAt > 1.6 && resumeAt < 2.4,
    `resumed at ${resumeAt}s into the paragraph, wanted the third sentence (~2s)`,
  );
  // The paragraph is still the one being read — the seek is inside it.
  assert.ok(
    requests.some((url) => /[?&]from=1(&|$)/.test(url)),
    `no bundle was requested from the saved paragraph: ${JSON.stringify(requests)}`,
  );
});

test("the sentence being read is part of the saved position", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, puts } = await openReader(browser, t);
  await startReading(page);
  // Play long enough to leave the first sentence behind (3 s per paragraph).
  await waitForCard(page, PARAGRAPHS[1].slice(0, 20));
  const deadline = Date.now() + 15000;
  let saved = null;
  while (Date.now() < deadline) {
    saved = puts.map((state) => state?.pos).find((pos) => pos && Number.isFinite(pos.part));
    if (saved) break;
    await page.waitForTimeout(250);
  }
  assert.ok(saved, `no position carried a sentence index: ${JSON.stringify(puts)}`);
  assert.ok(saved.part >= 1, `saved part ${saved.part} should be past the paragraph's first sentence`);
});
