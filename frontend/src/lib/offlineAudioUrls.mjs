/* Pure URL and index helpers for the offline audio downloader.
   Dependency-free so `node --test` can cover them: every URL built here must be
   byte-identical to what the reader requests later, because the Cache API matches
   on the exact string. */

import { apiUrl } from "./apiBase.mjs";

/** 24 kbps Opus: measured 10.1 MB per hour, 4.8x smaller than the bundle. */
export const AUDIO_QUALITY = 24;
/** Offered in the panel; 24 is the default because the phone is the constraint. */
export const AUDIO_QUALITIES = [24, 32, 48];

function query(path, voice, q, extra = {}) {
  const params = { path, q: String(q ?? AUDIO_QUALITY), ...extra };
  if (voice) params.voice = voice;
  return new URLSearchParams(params).toString();
}

/** One chapter's pack bytes (the downloader stores this exact URL). */
export function offlineChapterUrl(path, n, voice = "", q = AUDIO_QUALITY) {
  return apiUrl(`/api/tts/offline/chapter?${query(path, voice, q, { n: String(n) })}`);
}

/** The same chapter's timeline, cached next to the audio so playback needs no network. */
export function offlineMetaUrl(path, n, voice = "", q = AUDIO_QUALITY) {
  return `${offlineChapterUrl(path, n, voice, q)}&meta=1`;
}

export function offlineManifestUrl(path, voice = "", q = AUDIO_QUALITY) {
  return apiUrl(`/api/tts/offline/manifest?${query(path, voice, q)}`);
}

export function offlinePacksUrl(path, voice = "", q = AUDIO_QUALITY) {
  return apiUrl(`/api/tts/offline/packs?${query(path, voice, q)}`);
}

export function offlineStatusUrl(path, voice = "", q = AUDIO_QUALITY) {
  return apiUrl(`/api/tts/offline/status?${query(path, voice, q)}`);
}

/** Index key: one entry per book *and voice* (a new voice is new audio). */
export function audioKey(path, voice = "", q = AUDIO_QUALITY) {
  return `${path}|${voice || ""}|${q}`;
}

/** Bytes still missing for a book, given what the phone already has. */
export function missingBytes(manifest, chapters = []) {
  const have = new Set(chapters.map((entry) => entry.n));
  return (manifest?.chapters || [])
    .filter((entry) => !have.has(entry.n))
    .reduce((sum, entry) => sum + (entry.bytes || 0), 0);
}

/** How many chapters of the manifest are both buildable and downloaded. */
export function downloadProgress(manifest, chapters = []) {
  const have = new Set(chapters.map((entry) => entry.n));
  const total = (manifest?.chapters || []).length;
  const done = (manifest?.chapters || []).filter((entry) => have.has(entry.n)).length;
  return { done, total, pct: total ? Math.round((done / total) * 100) : 0 };
}

/** Add (or replace) one chapter in an entry, keeping the list sorted by number. */
export function withChapter(entry, chapter) {
  const chapters = (entry.chapters || []).filter((item) => item.n !== chapter.n);
  chapters.push({ n: chapter.n, bytes: chapter.bytes || 0, urls: chapter.urls || [] });
  chapters.sort((a, b) => a.n - b.n);
  const bytes = chapters.reduce((sum, item) => sum + (item.bytes || 0), 0);
  return { ...entry, chapters, bytes, at: Date.now() };
}

/** Does this index entry already hold the chapter? */
export function hasChapter(entry, n) {
  return Boolean(entry && (entry.chapters || []).some((item) => item.n === n));
}

/** The cached URLs of one chapter, flattened for removal. */
export function chapterUrls(entry) {
  return (entry?.chapters || []).flatMap((item) => item.urls || []);
}

/** A short Vietnamese size label is the caller's job; this only says MB. */
export function megabytes(bytes) {
  return Math.round(((bytes || 0) / (1024 * 1024)) * 10) / 10;
}
