import test from "node:test";
import assert from "node:assert/strict";
import {
  AUDIO_QUALITY,
  audioKey,
  chapterUrls,
  downloadProgress,
  megabytes,
  missingBytes,
  offlineChapterUrl,
  offlineManifestUrl,
  offlineMetaUrl,
  offlinePacksUrl,
  offlineStatusUrl,
  withChapter,
  hasChapter,
} from "../src/lib/offlineAudioUrls.mjs";

const BASE = "http://localhost";
const PATH = "var/books/Truyện dịch.epub.translated.epub";
const VOICE = "Ngọc Huyền";

test("24 kbps is the default quality", () => {
  assert.equal(AUDIO_QUALITY, 24);
  assert.match(offlineChapterUrl(PATH, 5), /q=24/);
});

test("chapter urls carry path, chapter, voice and quality", () => {
  const url = new URL(offlineChapterUrl(PATH, 42, VOICE, 32), BASE);
  assert.equal(url.pathname, "/api/tts/offline/chapter");
  assert.equal(url.searchParams.get("path"), PATH);
  assert.equal(url.searchParams.get("n"), "42");
  assert.equal(url.searchParams.get("voice"), VOICE);
  assert.equal(url.searchParams.get("q"), "32");
});

test("the meta url is the chapter url plus meta=1", () => {
  // Same string the service worker matches, so the download lands on the key
  // the player will ask for.
  assert.equal(offlineMetaUrl(PATH, 7, VOICE), `${offlineChapterUrl(PATH, 7, VOICE)}&meta=1`);
});

test("no voice means no voice parameter, not an empty one", () => {
  for (const url of [
    offlineChapterUrl(PATH, 1),
    offlineManifestUrl(PATH),
    offlinePacksUrl(PATH),
    offlineStatusUrl(PATH),
  ]) {
    assert.equal(new URL(url, BASE).searchParams.has("voice"), false, url);
  }
});

test("every endpoint stays on the offline paths the server registers", () => {
  assert.equal(new URL(offlineManifestUrl(PATH), BASE).pathname, "/api/tts/offline/manifest");
  assert.equal(new URL(offlinePacksUrl(PATH), BASE).pathname, "/api/tts/offline/packs");
  assert.equal(new URL(offlineStatusUrl(PATH), BASE).pathname, "/api/tts/offline/status");
});

test("the index key separates books, voices and qualities", () => {
  assert.equal(audioKey(PATH, VOICE, 24), `${PATH}|${VOICE}|24`);
  assert.notEqual(audioKey(PATH, VOICE, 24), audioKey(PATH, "Khác", 24));
  assert.notEqual(audioKey(PATH, VOICE, 24), audioKey(PATH, VOICE, 48));
});

test("adding a chapter keeps the list sorted and the total honest", () => {
  let entry = { key: "k", path: PATH, voice: "", q: 24, chapters: [], bytes: 0, at: 0, complete: false };
  entry = withChapter(entry, { n: 3, bytes: 300, urls: ["c"] });
  entry = withChapter(entry, { n: 1, bytes: 100, urls: ["a"] });
  entry = withChapter(entry, { n: 2, bytes: 200, urls: ["b"] });
  assert.deepEqual(entry.chapters.map((c) => c.n), [1, 2, 3]);
  assert.equal(entry.bytes, 600);
  assert.equal(hasChapter(entry, 2), true);
  assert.equal(hasChapter(entry, 9), false);
  assert.deepEqual(chapterUrls(entry), ["a", "b", "c"]);
});

test("re-adding the same chapter replaces it instead of doubling the bytes", () => {
  let entry = { key: "k", path: PATH, voice: "", q: 24, chapters: [], bytes: 0, at: 0, complete: false };
  entry = withChapter(entry, { n: 1, bytes: 100, urls: ["a"] });
  entry = withChapter(entry, { n: 1, bytes: 150, urls: ["a"] });
  assert.equal(entry.chapters.length, 1);
  assert.equal(entry.bytes, 150);
});

test("progress counts only the chapters of the manifest", () => {
  const manifest = { chapters: [{ n: 1 }, { n: 2 }, { n: 3 }, { n: 4 }] };
  const chapters = [{ n: 2, bytes: 10, urls: [] }];
  assert.deepEqual(downloadProgress(manifest, chapters), { done: 1, total: 4, pct: 25 });
  assert.deepEqual(downloadProgress(null, chapters), { done: 0, total: 0, pct: 0 });
});

test("the missing-bytes estimate subtracts what the phone already has", () => {
  const manifest = { chapters: [{ n: 1, bytes: 100 }, { n: 2, bytes: 200 }, { n: 3, bytes: 300 }] };
  assert.equal(missingBytes(manifest, [{ n: 2, bytes: 200, urls: [] }]), 400);
  assert.equal(missingBytes(manifest, []), 600);
  assert.equal(missingBytes(null, []), 0);
});

test("sizes are rounded for the panel, not truncated to zero", () => {
  assert.equal(megabytes(1_048_576), 1);
  assert.equal(megabytes(2_700_000), 2.6);
  assert.equal(megabytes(0), 0);
});
