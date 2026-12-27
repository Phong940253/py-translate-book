// Downloads: complete only when the book is really there, refreshable, and
// usable in the Android build, where the API is another origin.
import test from "node:test";
import assert from "node:assert/strict";
import { installBrowser, json, load } from "./helpers/browser.mjs";

installBrowser();
const offline = await load("lib/offline.ts");
const audioUrls = await load("lib/offlineAudioUrls.mjs");
const offlineAudio = await load("lib/offlineAudio.ts");
const { apiUrl } = await load("lib/apiBase.mjs");
const { loadDocHtml } = await load("lib/readerDoc.mjs");
const { cachedResponse } = await load("lib/offlineFallback.mjs");
const { requestBundle, resolveChapterSource } = await load("features/reader/audio/chapterSource.ts");

function bookServer({ total = 5, doc }) {
  const seen = [];
  globalThis.fetch = async (request) => {
    const url = String(request.url || request);
    seen.push(url);
    if (url.includes("/reader/meta")) return json({ total });
    if (url.includes("/reader/doc?")) return doc(Number(new URL(url, "http://web.test").searchParams.get("n")));
    if (url.includes("/reader/res")) return new Response("bytes", { headers: { "content-type": "image/png" } });
    return json({});
  };
  return seen;
}
// One path per test: the module keeps its index in memory.
const entryOf = (path) => offline.readOfflineIndex().find((entry) => entry.path === path);
const chapterDocs = (entry) => entry.urls.filter((url) => url.includes("/reader/doc?")).length;

test("a server that goes away leaves the download resumable (H25)", async () => {
  installBrowser();
  let down = true;
  bookServer({ doc: (n) => (n >= 3 && down ? json({ error: "offline" }, 503) : new Response(`<p>${n}</p>`)) });
  const first = await offline.downloadBook("b0.epub", "B");
  assert.equal(first.ok, false);
  assert.equal(entryOf("b0.epub").complete, false);
  down = false;
  assert.equal((await offline.downloadBook("b0.epub", "B")).ok, true);
  const entry = entryOf("b0.epub");
  assert.equal(entry.complete, true);
  assert.equal(chapterDocs(entry), 5);
});

test("a chapter the server cannot parse does not block the rest", async () => {
  installBrowser();
  bookServer({ doc: (n) => (n === 2 ? json({ error: "bad" }, 422) : new Response("<p>x</p>")) });
  assert.equal((await offline.downloadBook("b1.epub", "B")).ok, true);
  assert.equal(chapterDocs(entryOf("b1.epub")), 4);
});

test("refresh replaces the text and survives a failure half way (M49)", async () => {
  installBrowser();
  let version = "one";
  let down = false;
  bookServer({ doc: (n) => (down && n > 2 ? json({}, 503) : new Response(`<p>${version}</p>`)) });
  await offline.downloadBook("b2.epub", "B");
  version = "two";
  await offline.downloadBook("b2.epub", "B", { refresh: true });
  const text = async (n) => {
    const url = entryOf("b2.epub").urls.find((each) => each.includes("/reader/doc?") && each.includes(`n=${n}`));
    return (await caches.match(url)).text();
  };
  assert.equal(await text(5), "<p>two</p>");
  version = "three";
  down = true;
  assert.equal((await offline.downloadBook("b2.epub", "B", { refresh: true })).ok, false);
  assert.equal(entryOf("b2.epub").complete, true, "the old copy still opens every chapter");
  assert.match(await text(5), /two|three/);
});

test("on Android pictures come from the API host and are shown without it (M48)", async () => {
  installBrowser({ native: true });
  const host = apiUrl("/");
  assert.match(host, /^https?:\/\//, "the native build talks to another origin");
  const seen = bookServer({
    total: 1,
    doc: () => new Response('<img src="/api/reader/res?ref=a.png&amp;path=b.epub">'),
  });
  assert.equal((await offline.downloadBook("b3.epub", "B")).ok, true);
  const res = seen.filter((url) => url.includes("/reader/res"));
  assert.ok(res.length && res.every((url) => url.startsWith(host)), res.join());

  globalThis.fetch = async () => { throw new TypeError("offline"); };
  const doc = entryOf("b3.epub").urls.find((url) => url.includes("/reader/doc?"));
  const html = await loadDocHtml(doc);
  assert.match(html, /src="data:image\/png;base64,/);
});

async function storePack() {
  const url = audioUrls.offlineChapterUrl("b.epub", 1, "", 24);
  const metaUrl = audioUrls.offlineMetaUrl("b.epub", 1, "", 24);
  const cache = await caches.open(offlineAudio.CACHE_NAME);
  await cache.put(url, new Response("audio-bytes"));
  await cache.put(metaUrl, json({ available: true, items: [{ i: 0 }] }));
  localStorage.setItem(offlineAudio.INDEX_KEY, JSON.stringify([{
    key: audioUrls.audioKey("b.epub", "", 24), path: "b.epub", voice: "", q: 24, complete: true,
    bytes: 1, at: 1, chapters: [{ n: 1, bytes: 1, urls: [url, metaUrl] }],
  }]));
}

test("a downloaded pack plays on Android with no server at all (H26)", async () => {
  installBrowser({ native: true });
  await storePack();
  globalThis.fetch = async () => { throw new TypeError("offline"); };
  let asked = 0;
  const source = await resolveChapterSource({
    path: "b.epub", chapter: 1, voice: "", index: 0, loadBundle: async () => { asked += 1; return null; },
  });
  assert.equal(source?.covered, true);
  assert.match(source.url, /^blob:/, "the bytes, not a URL nobody answers");
  assert.equal(asked, 0);
  assert.ok(await cachedResponse(audioUrls.offlineChapterUrl("b.epub", 1, "", 24)));
});

test("audio build is asked for on the API host and a lost job ends the wait (H27)", async () => {
  installBrowser({ native: true });
  const seen = [];
  const realTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms, ...args) => realTimeout(fn, Math.min(ms, 1), ...args);
  try {
    globalThis.fetch = async (request) => {
      const url = String(request.url || request);
      seen.push(url);
      if (url.includes("/build")) return json({ state: "running" });
      if (url.includes("/manifest")) return json({ total: 2, chapters: [{ n: 1 }, { n: 2 }] });
      if (url.includes("/status")) return json({ state: "idle" });
      return json({ chapters: [] });
    };
    const job = offlineAudio.downloadBookAudio({ path: "b.epub", name: "B", voice: "", chapters: 2 });
    const outcome = await Promise.race([
      job.then(() => "finished", () => "finished"),
      new Promise((done) => realTimeout(() => done("still polling"), 1500)),
    ]);
    offlineAudio.cancelAudioDownload("b.epub");
    assert.equal(outcome, "finished");
    assert.ok(seen.filter((url) => url.includes("/build")).every((url) => url.startsWith(apiUrl("/"))), seen.join());
  } finally {
    globalThis.setTimeout = realTimeout;
  }
});

test("a refused render falls back at once, a loading model is waited for", async () => {
  installBrowser();
  const ask = async (status, error) => {
    let starts = 0;
    globalThis.fetch = async (request) => {
      if (String(request.url || request).includes("/tts/cache/start")) starts += 1;
      return json({ error }, status);
    };
    const source = await requestBundle({
      path: "b.epub", chapter: 1, voice: "", index: 0,
      loadBundle: async () => null,
      cancelled: () => starts >= 2,
    });
    assert.equal(source, null);
    return starts;
  };
  assert.equal(await ask(401, "cần đăng nhập"), 1);
  assert.equal(await ask(502, "bad gateway"), 1);
  assert.equal(await ask(503, "tts not ready (state=error)"), 1);
  assert.equal(await ask(503, "tts not ready (state=loading)"), 2);
});
