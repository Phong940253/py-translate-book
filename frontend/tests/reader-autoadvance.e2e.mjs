// Read-aloud must not go silent when the reader crosses a chapter boundary.
//
// Everything server-side is mocked (meta, chapter items, the /api/reader/doc iframe and
// a TTS stream of short silent WAVs), so this runs against the built app with
// no flask server and no TTS model. What it checks is the browser-side rule:
// "a new chapter keeps reading aloud".
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";
const TOTAL = 8;

// Chapter-specific wording: the assertion "this chapter was spoken" must not
// be satisfied by the previous chapter's text.
const paraText = (n, index) => `Đoạn ${index + 1} của chương ${n} được đọc to lên.`;
const PARAS = [0, 1, 2];

function chapterItems(n) {
  const items = [{ i: 0, type: "h2", text: `Chương ${n}` }];
  PARAS.forEach((index) => items.push({ i: index + 1, type: "p", text: paraText(n, index) }));
  return items;
}

function docHtml(n) {
  const body = PARAS.map((index) => `<p>${paraText(n, index)}</p>`).join("");
  return `<html><body class="rd"><div class="rd-content"><h2>Chương ${n}</h2>${body}</div></body></html>`;
}

async function waitFor(check, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await check()) return;
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error(`timed out waiting for ${label}`);
}

function chapterOf(page) {
  return page.evaluate(() => {
    const match = window.location.search.match(/[?&]n=(\d+)/);
    return match ? Number(match[1]) : null;
  });
}

/** True while an <audio> element is really playing (not just prefetched). */
function plays(page) {
  return page.evaluate(() => window.__plays || 0);
}

function heading(page) {
  return page.evaluate(
    () => document.querySelector("iframe")?.contentDocument?.querySelector("h2")?.textContent || "",
  );
}

/** Open the reader on chapter 1 with every server call mocked. */
async function openReader(browser, t) {
  // The app registers a service worker; requests it makes are invisible to
  // page.route(), so the mocks below would never be used.
  const context = await browser.newContext({
    viewport: { width: 1280, height: 900 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();
  // The player builds `new Audio()` elements that never enter the DOM, and it
  // reuses one of them, so count play() calls: a new chapter means a new
  // play(), while cached/prefetched audio produces none.
  await page.addInitScript(() => {
    window.__plays = 0;
    const native = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function patchedPlay(...args) {
      window.__plays += 1;
      return native.apply(this, args);
    };
  });

  const spoken = [];       // text sent to the TTS stream, in order

  await page.route("**/api/reader/doc**", (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get("n") || 1);
    return route.fulfill({ status: 200, contentType: "text/html", body: docHtml(n) });
  });
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        title: "Sách thử", author: "ai đó", total: TOTAL, chapters: [], path: "test.epub",
      }),
    }),
  );
  await page.route("**/api/reader/chapter**", async (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get("n") || 1);
    // Real chapters take a few hundred ms to arrive, so the iframe document is
    // usually in place first — the ordering that broke auto-play.
    await new Promise((resolve) => setTimeout(resolve, 600));
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ n, title: `Chương ${n}`, items: chapterItems(n), chars: 200 }),
    });
  });
  await page.route("**/api/reader/state**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: "{}" }),
  );
  await page.route("**/api/reader/annotations**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: '{"anns":[]}' }),
  );
  await page.route("**/api/reader/toc**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: '{"toc":[],"landmarks":[],"pages":[]}' }),
  );
  await page.route("**/api/tts/cache/inspect**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: '{"pieces":3,"cached":0,"fill":0,"disk":{"files":0,"bytes":0},"job":null}',
    }),
  );
  await page.route("**/api/tts/voices**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        state: "ready", default: "v1", voices: [{ id: "v1", label: "Giọng 1" }],
      }),
    }),
  );

  // One stream frame: [u32 headerLen][header json][u32 wavLen][wav]
  const wav = buildSilentWav();
  const frame = Buffer.concat([frameHeader({ s: 0, e: 1, segs: [] }), framesLength(wav), wav]);
  await page.route("**/api/tts/stream**", (route) => {
    try { spoken.push(JSON.parse(route.request().postData() || "{}").text || ""); } catch { /* ignore */ }
    return route.fulfill({ status: 200, contentType: "application/octet-stream", body: frame });
  });

  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await waitFor(async () => Boolean(await heading(page)), 15000, "chapter 1 to load");
  return { page, spoken };
}

async function pressPlay(page) {
  await page.getByRole("button", { name: "Đọc aloud / TTS" }).click();
  await page.getByRole("button", { name: /Đọc chương|Tiếp tục đọc/ }).first().click();
}

function spokeChapter(spoken, n) {
  const texts = new Set(chapterItems(n).map((item) => item.text));
  return spoken.some((text) => text && texts.has(text));
}

test("read-aloud moves on to the next chapter by itself", async (t) => {
  const browser = await chromium.launch({
    headless: true,
    args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"],
  });
  t.after(() => browser.close());
  const { page, spoken } = await openReader(browser, t);

  await pressPlay(page);
  await waitFor(() => spokeChapter(spoken, 1), 15000, "chapter 1 audio");

  // Reaching the end of chapter 1 must start chapter 2, not fall silent.
  await waitFor(() => chapterOf(page).then((n) => n > 1), 30000, "chapter 2 to load");
  const n = (await chapterOf(page)) || 2;
  await waitFor(() => spokeChapter(spoken, n), 25000, `chapter ${n} audio`);
  // ...and it must be audible, not merely prefetched.
  await waitFor(async () => (await plays(page)) > 0, 25000, `chapter ${n} to play`);
  assert.ok(spokeChapter(spoken, n), `spoken: ${JSON.stringify(spoken)}`);
});

test("a manual chapter jump keeps reading the new chapter", async (t) => {
  const browser = await chromium.launch({
    headless: true,
    args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"],
  });
  t.after(() => browser.close());
  const { page, spoken } = await openReader(browser, t);

  await pressPlay(page);
  await waitFor(() => spoken.length > 0, 15000, "chapter 1 audio");

  // Jump mid-chapter: the session must continue in the new chapter.
  const before = (await chapterOf(page)) || 1;
  const playsBefore = await plays(page);
  await page.getByRole("button", { name: "Chương sau" }).first().click();
  await waitFor(() => chapterOf(page).then((n) => n > before), 25000,
    "the next chapter to load");
  const n = (await chapterOf(page)) || before + 1;
  await waitFor(() => spokeChapter(spoken, n), 25000, `chapter ${n} audio after the jump`);
  await waitFor(async () => (await plays(page)) > before, 25000,
    `chapter ${n} to play after the jump`);
});

test("pressing next near the end of a chapter advances exactly one chapter", async (t) => {
  const browser = await chromium.launch({
    headless: true,
    args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"],
  });
  t.after(() => browser.close());
  const { page, spoken } = await openReader(browser, t);

  await pressPlay(page);
  // One play() per paragraph: the third one is chapter 1's last paragraph, so
  // the click lands while its audio is still running and the session ends a
  // moment later - the race that used to skip a chapter.
  await waitFor(async () => (await plays(page)) >= 3, 20000, "the last paragraph of chapter 1");
  assert.equal(await chapterOf(page), 1);

  await page.getByRole("button", { name: "Chương sau" }).first().click();
  await waitFor(() => chapterOf(page).then((n) => n === 2), 15000, "chapter 2 to load");

  // The old session ending must not push the reader one chapter further.
  await new Promise((resolve) => setTimeout(resolve, 4000));
  assert.equal(await chapterOf(page), 2, `chapters seen: ${JSON.stringify(spoken)}`);
  await waitFor(() => spokeChapter(spoken, 2), 20000, "chapter 2 audio");
});

function buildSilentWav() {
  const rate = 48000;
  const frames = 57600;     // ~1.2 s per paragraph, so a jump can happen mid-chapter
  const size = 44 + frames * 2;
  const buf = Buffer.alloc(size);
  buf.write("RIFF", 0, "ascii");
  buf.writeUInt32LE(size - 8, 4);
  buf.write("WAVE", 8, "ascii");
  buf.write("fmt ", 12, "ascii");
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(1, 22);
  buf.writeUInt32LE(rate, 24);
  buf.writeUInt32LE(rate * 2, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write("data", 36, "ascii");
  buf.writeUInt32LE(frames * 2, 40);
  return buf;
}

function frameHeader(header) {
  const json = Buffer.from(JSON.stringify(header), "utf8");
  const out = Buffer.alloc(4 + json.length);
  out.writeUInt32BE(json.length, 0);
  json.copy(out, 4);
  return out;
}

function framesLength(wav) {
  const out = Buffer.alloc(4);
  out.writeUInt32BE(wav.length, 0);
  return out;
}
