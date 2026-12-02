// "The voice moved to the next chapter, the page did not."
//
// In the Android app the reading session belongs to `PlaybackService`, and that
// service carries a queue of the next chapters — the only way reading survives a
// frozen WebView. When the queue advances, the audio reads chapter N+1 while the
// text, the paragraph card and the sentence highlight stay on chapter N. It was
// reported as "the highlight is stuck on the old chapter", which is exactly what
// it looks like: two different chapters on screen and in the ear.
//
// The page now follows the service (poll while visible), shows the chapter it
// moved to, and adopts the session at the paragraph the voice is on instead of
// restarting that chapter from its first line.
//
// The service is a stub (`window.PytbAudio`) so the test needs no phone: the
// page cannot tell the difference, and the advance is then a single write.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const PARAGRAPHS = ["Đoạn một.", "Đoạn hai.", "Đoạn ba."];

/** Manifest shape `/api/tts/chapter-audio?meta=1` answers with. */
const META = {
  available: true,
  exact: true,
  total: 9,
  sr: 16000,
  bytes: 1,
  // `parts` is what the sentence highlight is painted from: three pieces per
  // paragraph, so "the sentence moves inside the paragraph" is observable.
  items: PARAGRAPHS.map((_, index) => ({
    i: index + 1,
    start: index * 3,
    dur: 3,
    parts: [[0, 2, 8000], [2, 4, 8000], [4, 6, 8000]],
  })),
};

async function openReader(browser, t) {
  const context = await browser.newContext({
    viewport: { width: 1100, height: 800 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();
  const audioRequests = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/tts/chapter-audio")) audioRequests.push(request.url());
  });

  // Stand-in for the foreground service. `state()` is the only thing the page
  // asks of it here; the rest is recorded so the test can tell "adopted chapter
  // 2 at the right paragraph" from "started chapter 2 from the top".
  await page.addInitScript((origin) => {
    // The native player only takes *absolute* URLs (`playableNatively`): in the
    // app the API lives on the LAN, not on the page's own origin. Without this
    // the reader correctly falls back to the page's own <audio> element and the
    // bridge below would never be asked to play. (`window.location.origin` is
    // "null" here — this script also runs on the first about:blank.)
    try {
      window.localStorage.setItem("pytb.apiBase", origin);
    } catch {
      // storage unavailable: the rest of the stub still works
    }
    window.__svc = { active: true, playing: true, chapter: 1, position: 0, duration: 9 };
    window.__svcCalls = { play: [], stop: 0, pause: 0, queue: [] };
    window.PytbAudio = {
      state: () => JSON.stringify(window.__svc),
      play: (url, title, subtitle, chapter, rate, start) => {
        window.__svcCalls.play.push({ url: String(url), chapter, start });
      },
      pause: () => { window.__svcCalls.pause += 1; },
      resume: () => {},
      stop: () => { window.__svcCalls.stop += 1; },
      queue: (json) => {
        try {
          window.__svcCalls.queue.push(...JSON.parse(String(json || "[]")));
        } catch {
          window.__svcCalls.queue.push("bad json");
        }
      },
      seek: () => {},
      setRate: () => {},
    };
  }, baseUrl.replace(/\/$/, ""));

  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ title: "Sách thử", author: "ai đó", total: 5, chapters: [], path: "test.epub" }),
    }),
  );
  await page.route("**/api/reader/chapter?**", (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get("n") || 1);
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        n,
        title: `Chương ${n}`,
        items: [
          { i: 0, type: "h2", text: `Chương ${n}` },
          ...PARAGRAPHS.map((text, index) => ({ i: index + 1, type: "p", text: `${text} (chương ${n})` })),
        ],
        chars: 200,
      }),
    });
  });
  await page.route("**/api/reader/doc**", (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get("n") || 1);
    route.fulfill({
      status: 200,
      contentType: "text/html",
      body: `<html><body class="rd"><h2>Chương ${n}</h2>`
        + PARAGRAPHS.map((p) => `<p>${p} (chương ${n})</p>`).join("")
        + "</body></html>",
    });
  });
  await page.route("**/api/reader/state**", (route) => {
    if (route.request().method() === "PUT") {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ settings: {} }),
    });
  });
  for (const pattern of [
    "**/api/reader/annotations**", "**/api/reader/toc**", "**/api/reader/search**",
    "**/api/tts/cache/inspect**", "**/api/tts/cache/status**", "**/api/music**",
    "**/api/library/items**", "**/api/jobs**",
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
  await page.route("**/api/tts/chapter-audio**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(META) }),
  );

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe", { timeout: 15000 });
  return { page, audioRequests };
}

/** The chapter the reader is showing, read from the document it rendered. */
async function shownChapter(page) {
  return page.evaluate(() => {
    const frame = document.querySelector("iframe");
    const text = frame?.contentDocument?.querySelector("h2")?.textContent || "";
    const match = /Chương (\d+)/.exec(text);
    return match ? Number(match[1]) : null;
  });
}

test("the page follows the service into the next chapter", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);

  assert.equal(await shownChapter(page), 1, "the reader starts on chapter 1");

  // The service crossed the boundary on its own (screen off, queue advance).
  await page.evaluate(() => {
    window.__svc = { active: true, playing: true, chapter: 2, position: 6.5, duration: 9 };
  });

  await page.waitForFunction(
    () => /(?:^|[?&])n=2(?:&|$)/.test(window.location.search),
    null,
    { timeout: 6000 },
  );
  await page.waitForFunction(
    () => /Chương 2/.test(document.querySelector("iframe")?.contentDocument?.querySelector("h2")?.textContent || ""),
    null,
    { timeout: 6000 },
  );
  assert.equal(await shownChapter(page), 2);
});

test("following does not stop the voice it is following", async (t) => {
  // The phone report that shipped 1.14: the chapter appeared on screen and the
  // audio died right after it. Following used to stop the service and replay
  // the chapter from the paragraph, which on a real device meant silence while
  // the new render loaded — and, when that render was refused, silence for good.
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);
  await page.waitForFunction(
    () => /Chương 1/.test(document.querySelector("iframe")?.contentDocument?.querySelector("h2")?.textContent || ""),
    null,
    { timeout: 6000 },
  );

  // Whatever the reader did at load is not the question; the question is what
  // it does *to the running session* when it follows it.
  const before = await page.evaluate(() => ({ stop: window.__svcCalls.stop, plays: window.__svcCalls.play.length }));
  await page.evaluate(() => {
    window.__svc = { active: true, playing: true, chapter: 2, position: 6.5, duration: 9 };
  });
  await page.waitForFunction(
    () => /Chương 2/.test(document.querySelector("iframe")?.contentDocument?.querySelector("h2")?.textContent || ""),
    null,
    { timeout: 8000 },
  );
  await page.waitForTimeout(1500);

  const calls = await page.evaluate(() => window.__svcCalls);
  assert.equal(calls.stop - before.stop, 0,
    `the service was stopped while following it: ${JSON.stringify(calls)}`);
  assert.equal(calls.play.length - before.plays, 0,
    `a second player was started: ${JSON.stringify(calls.play)}`);
});

test("the card and the highlight move to the paragraph being read", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);
  await page.waitForFunction(
    () => /Chương 1/.test(document.querySelector("iframe")?.contentDocument?.querySelector("h2")?.textContent || ""),
    null,
    { timeout: 6000 },
  );

  // 6.5 s into a 9 s chapter: each paragraph is 3 s, so the voice is on the
  // third one (`i = 3` in the manifest above).
  await page.evaluate(() => {
    window.__svc = { active: true, playing: true, chapter: 2, position: 6.5, duration: 9 };
  });

  await page.waitForFunction(
    () => {
      const doc = document.querySelector("iframe")?.contentDocument;
      const band = doc?.querySelector(".rd-tts-active");
      return Boolean(band) && /Đoạn ba/.test(band.textContent || "");
    },
    null,
    { timeout: 10000 },
  );
  const lit = await page.evaluate(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return doc?.querySelector(".rd-tts-active")?.textContent || "";
  });
  assert.match(lit, /chương 2/, `the band is in the chapter being read (got "${lit}")`);

  // The voice keeps going: the pump follows the playhead, not a frozen sample.
  await page.evaluate(() => {
    window.__svc = { active: true, playing: true, chapter: 2, position: 0.2, duration: 9 };
  });
  await page.waitForFunction(
    () => /Đoạn một/.test(document.querySelector("iframe")?.contentDocument?.querySelector(".rd-tts-active")?.textContent || ""),
    null,
    { timeout: 5000 },
  );

  // And the *sentence* inside it: a followed chapter used to come back with the
  // paragraph band only, no word-level mark at all ("segment highlight is gone").
  const sentence = await page.evaluate(() => {
    const doc = document.querySelector("iframe")?.contentDocument;
    return (doc?.querySelector(".rd-tts-sent")?.textContent || "");
  });
  assert.ok(sentence.length > 0, "the sentence inside the paragraph is highlighted");
  assert.ok("Đoạn một.".startsWith(sentence),
    `the lit piece belongs to the first paragraph (got "${sentence}")`);

  // Two thirds into that paragraph the mark has to move to its third piece.
  await page.evaluate(() => {
    window.__svc = { active: true, playing: true, chapter: 2, position: 2.6, duration: 9 };
  });
  await page.waitForFunction(
    (first) => {
      const doc = document.querySelector("iframe")?.contentDocument;
      const now = doc?.querySelector(".rd-tts-sent")?.textContent || "";
      return now.length > 0 && now !== first;
    },
    sentence,
    { timeout: 5000 },
  );
});

test("a paused service does not drag the page along", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);
  await page.waitForFunction(
    () => /Chương 1/.test(document.querySelector("iframe")?.contentDocument?.querySelector("h2")?.textContent || ""),
    null,
    { timeout: 6000 },
  );

  await page.evaluate(() => {
    window.__svc = { active: false, playing: false, chapter: 2, position: 6.5, duration: 9 };
  });
  await page.waitForTimeout(2500);
  assert.equal(await shownChapter(page), 1, "a stopped session must leave the text alone");
});

test("a followed chapter is given a queue, so the session can keep going", async (t) => {
  // The queue handed to `play()` is two deep. The page follows the voice but
  // does not own the session, so nobody filled it again: after those two
  // chapters the service stopped by itself ("read-aloud stops after a few
  // chapters").
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);
  await page.waitForFunction(
    () => /Chương 1/.test(document.querySelector("iframe")?.contentDocument?.querySelector("h2")?.textContent || ""),
    null,
    { timeout: 6000 },
  );

  await page.evaluate(() => {
    window.__svc = { active: true, playing: true, chapter: 2, position: 6.5, duration: 9 };
  });
  await page.waitForFunction(
    () => /Chương 2/.test(document.querySelector("iframe")?.contentDocument?.querySelector("h2")?.textContent || ""),
    null,
    { timeout: 8000 },
  );
  await page.waitForFunction(
    () => (window.__svcCalls.queue || []).some((track) => track.chapter === 3),
    null,
    { timeout: 6000 },
  );
  const queued = await page.evaluate(() => window.__svcCalls.queue.map((track) => track.chapter));
  assert.deepEqual(queued.slice(0, 2), [3, 4], `chapters queued after chapter 2: ${JSON.stringify(queued)}`);
  assert.ok(queued.every((chapter) => chapter <= 5), "the queue stops at the end of the book (5 chapters)");
});
