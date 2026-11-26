import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { access } from "node:fs/promises";

const sw = await readFile(new URL("../public/sw.js", import.meta.url), "utf8");

test("the downloaded-book cache survives activation and the LRU budget", () => {
  assert.match(sw, /const OFFLINE = "pytb-v2-offline"/);
  assert.match(sw, /key !== CACHE && key !== OFFLINE/, "activate() must keep book downloads");
  // LRU trimming only runs through put(), which the book cache never uses.
  assert.ok(!/OFFLINE\)\.then[\s\S]{0,120}KEEP/.test(sw));
});

test("the shell cache version changed so installed workers update", () => {
  // Bump this whenever the shell changes; an installed worker keeps the old copy
  // until the name changes, and activate() deletes whatever is not listed.
  assert.match(sw, /const CACHE = "pytb-app-v2"/);
});

test("installing caches the hashed assets, not just the html", () => {
  // The first page load happens before the worker controls it, so its JS/CSS are
  // never seen by the fetch handler: without reading index.html the first offline
  // reload is an empty page.
  assert.ok(sw.includes("precacheShell"), "the worker does not precache the shell");
  assert.ok(/matchAll\(.*assets/.test(sw), "the precache does not look for built assets");
});

test("downloaded offline packs are never evicted by the worker", () => {
  // activate() deletes every cache it does not list: forgetting this one wiped
  // a user's whole downloaded audiobook on a shell update.
  assert.match(sw, /const OFFLINE_AUDIO = "pytb-tts-offline"/);
  assert.match(sw, /key !== OFFLINE_AUDIO/);
  assert.ok(sw.includes("/api/tts/offline/chapter"), "packs are not served from cache");
  assert.ok(!/OFFLINE_AUDIO[\s\S]{0,80}AUDIO_KEEP/.test(sw), "packs must not be trimmed");
});

test("chapter audio is cached, and only a bounded number of bundles", () => {
  assert.ok(sw.includes("/api/tts/chapter-audio"), "audio is skipped by the worker");
  assert.match(sw, /const AUDIO_KEEP = \d+/);
});

test("content matching covers every read endpoint the reader uses", () => {
  assert.ok(sw.includes(String.raw`\/api\/reader\/(meta|toc|doc|chapter|image|res)\?`), "reader reads");
  assert.ok(sw.includes(String.raw`\/api\/(books\/preview|books\/cover|reader\/chapter)\?`), "app reads");
  assert.ok(sw.includes(String.raw`\/api\/library(\?|$)`), "library list without a query string");
});

test("chapter documents are network-first under the root scope", () => {
  // No dedicated branch any more: the worker owns the whole origin, so a doc
  // navigation is matched by CONTENT_RX like any other reader read.
  assert.ok(!sw.includes('"/v2/doc"'), "no leftover /v2 scope branch");
  assert.match(sw, /async function fresh\(request, shell\)/);
});

test("reading position falls back to the book cache and stashes failed saves", () => {
  assert.ok(sw.includes('"/api/reader/state"'), "state endpoint branch");
  assert.ok(sw.includes("stashStateWrite"), "PUT while offline is kept locally");
  assert.match(sw, /request\.method === "GET"/);
});

test("uncached APIs answer a polite 503 instead of a dead fetch", () => {
  assert.match(sw, /status: 503/);
  assert.match(sw, /Mất kết nối máy chủ/);
});

test("the reading faces survive offline, and every precached name exists", async () => {
  // The chapter iframe asks for its own @font-face files; a downloaded book read
  // in an offline session must not fall back to Cambria because the worker never
  // cached them.
  assert.ok(sw.includes(String.raw`/^\/(assets\/|fonts\/|icon-`), "fonts are not cache-first");
  const listed = [...sw.matchAll(/"\/fonts\/([\w-]+\.woff2)"/g)].map((m) => m[1]);
  assert.ok(listed.length >= 10, `only ${listed.length} faces precached`);
  const missing = [];
  for (const name of listed) {
    try {
      await access(new URL(`../public/fonts/${name}`, import.meta.url));
    } catch {
      missing.push(name);
    }
  }
  assert.deepEqual(missing, [], "the worker precaches a face the build does not ship");
});
