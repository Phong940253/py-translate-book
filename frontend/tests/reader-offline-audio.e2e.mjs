// Offline audio packs, seen from the panel and then from the player:
//
//  1. the panel must say how big the book is *before* anything is downloaded
//     (the manifest is an estimate for unbuilt chapters, a size for built ones);
//  2. "Tải khoảng này" must actually land the bytes and the timeline in the
//     Cache API and record the chapters in the local index — that record is what
//     makes playback work with no network;
//  3. the player must prefer a downloaded pack over the server bundle, because
//     the whole point is that the audio is on the phone.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const PARAGRAPHS = ["Đoạn một.", "Đoạn hai.", "Đoạn ba."];

const META = {
  available: true,
  exact: true,
  total: 9,
  sr: 8000,
  bytes: 144000,
  items: PARAGRAPHS.map((_text, index) => ({
    i: index + 1,
    start: index * 3,
    dur: 3,
    parts: [],
  })),
};

/** Two chapters, ~2 MB each at 24 kbps — the shape a real manifest has. */
const MANIFEST = {
  chapters: [
    { n: 1, bytes: 1_980_000 },
    { n: 2, bytes: 2_140_000 },
  ],
  total: 2,
  bytes: 4_120_000,
  q: 24,
};

function fakeOgg(bytes = 4000) {
  const buf = Buffer.alloc(bytes);
  buf.write("OggS", 0);
  for (let i = 4; i < bytes; i += 1) buf[i] = i % 251;
  return buf;
}

async function openReader(browser, t) {
  const context = await browser.newContext({
    viewport: { width: 1100, height: 900 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();
  const requests = [];
  page.on("request", (request) => {
    if (/\/api\/tts\/(offline|chapter-audio)/.test(request.url())) requests.push(request.url());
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
      body: JSON.stringify({ title: "Sách thử", author: "ai đó", total: 2, chapters: [], path: "test.epub" }),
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
    "**/api/reader/annotations**", "**/api/reader/toc**", "**/api/reader/state**",
    "**/api/reader/search**", "**/api/tts/cache/inspect**", "**/api/tts/cache/status**",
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

  await page.route("**/api/tts/offline/manifest**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(MANIFEST) }),
  );
  await page.route("**/api/tts/offline/build**", (route) =>
    route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ job: { state: "running" } }) }),
  );
  await page.route("**/api/tts/offline/status**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ state: "done", done: 2 }) }),
  );
  await page.route("**/api/tts/offline/packs**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ chapters: MANIFEST.chapters, bytes: MANIFEST.bytes, q: 24 }),
    }),
  );
  await page.route("**/api/tts/offline/chapter**", (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get("meta") === "1") {
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(META) });
      return;
    }
    route.fulfill({
      status: 200,
      headers: { "Accept-Ranges": "bytes" },
      contentType: "audio/ogg",
      body: fakeOgg(),
    });
  });

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
  return { page, requests, context };
}

async function openPanel(page) {
  await page.getByRole("button", { name: "Đọc aloud / TTS" }).first().click();
  await page.waitForSelector('[role="dialog"]');
  return page.locator('[role="dialog"]').last();
}

test("the panel prices the book before downloading anything", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await openReader(browser, t);
  const panel = await openPanel(page);
  const section = panel.locator("section", { hasText: "Audio offline" }).first();
  await section.waitFor();
  // The estimate is the reason this section exists: "how big is this book?"
  await page.waitForFunction(() => {
    const text = document.body.innerText;
    return /Cả sách: 2 chương/.test(text) && /3[.,]9 MB/.test(text);
  }, null, { timeout: 10000 });
  assert.ok((await section.innerText()).includes("Tải cả sách"));
});

test("downloading stores the packs, the timeline and the index", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  const panel = await openPanel(page);
  const section = panel.locator("section", { hasText: "Audio offline" }).first();
  await section.waitFor();
  await section.getByRole("button", { name: "Tải khoảng này" }).click();

  await page.waitForFunction(() => {
    const raw = localStorage.getItem("v2.offline.audio");
    if (!raw) return false;
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) && parsed.length === 1 && parsed[0].chapters.length === 2;
  }, null, { timeout: 20000 });

  const stored = await page.evaluate(async () => {
    const cache = await caches.open("pytb-tts-offline");
    const keys = await cache.keys();
    const index = JSON.parse(localStorage.getItem("v2.offline.audio") || "[]");
    return {
      keys: keys.map((request) => new URL(request.url).search),
      bytes: index[0]?.bytes || 0,
      complete: Boolean(index[0]?.complete),
    };
  });
  // Per chapter: the audio plus its timeline. Four keys, not two — a pack
  // without its timing cannot be played by paragraph.
  assert.equal(stored.keys.length, 4);
  assert.ok(stored.keys.some((search) => search.includes("meta=1") === false));
  assert.ok(stored.keys.some((search) => search.includes("meta=1")));
  assert.equal(stored.complete, true);
  assert.ok(stored.bytes > 0);
  assert.ok(requests.some((url) => url.includes("/api/tts/offline/build")));
});

test("the player takes a downloaded pack instead of the server bundle", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, requests } = await openReader(browser, t);
  const panel = await openPanel(page);
  const section = panel.locator("section", { hasText: "Audio offline" }).first();
  await section.waitFor();
  await section.getByRole("button", { name: "Tải khoảng này" }).click();
  await page.waitForFunction(() => {
    const raw = localStorage.getItem("v2.offline.audio");
    return Boolean(raw) && JSON.parse(raw)[0]?.chapters?.length === 2;
  }, null, { timeout: 20000 });

  requests.length = 0;
  await panel.getByRole("button", { name: "Đọc chương" }).click();
  await page.waitForTimeout(1500);
  // The pack's audio is what the player opens. Its timeline is read straight
  // from the Cache API, so no request shows for it.
  assert.ok(
    requests.some((url) => url.includes("/api/tts/offline/chapter")),
    `no pack was used: ${requests.join(" ")}`,
  );
  assert.ok(
    !requests.some((url) => url.includes("/api/tts/chapter-audio")),
    `the server bundle was used: ${requests.join(" ")}`,
  );
});
