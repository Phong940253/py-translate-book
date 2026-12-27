/**
 * Offline audio packs for the phone: one small Opus file per chapter.
 *
 * The reader's normal audio is a bundle of per-paragraph MP3s (~111 kbps, and
 * hundreds of separate MPEG streams) that the server slices by byte range. That
 * works on the LAN and is hopeless offline. A *pack* is the same chapter
 * re-encoded once at 24 kbps into a single file with a timing sidecar, so it
 * downloads in a couple of MB per chapter and plays from the Cache API with no
 * server at all.
 *
 * Everything the app needs at playback time lives in two places: the Cache API
 * (bytes and the timeline JSON) and one `localStorage` index saying which
 * chapters are complete. The index is written *after* both cache entries, so a
 * half-finished chapter is re-downloaded rather than played as silence.
 */
import { useSyncExternalStore } from "react";
import { apiUrl } from "./apiBase.mjs";
import {
  AUDIO_QUALITY,
  audioKey,
  chapterUrls,
  downloadProgress,
  hasChapter,
  offlineChapterUrl,
  offlineManifestUrl,
  offlineMetaUrl,
  offlinePacksUrl,
  offlineStatusUrl,
  withChapter,
  type OfflineAudioBook,
  type OfflineAudioChapter,
  type OfflineAudioProgress,
} from "./offlineAudioUrls.mjs";

export const INDEX_KEY = "v2.offline.audio";
export const CACHE_NAME = "pytb-tts-offline";
/** Two at a time: the server is single-threaded and each request can build. */
const CONCURRENCY = 2;
const POLL_MS = 2000;

export type { OfflineAudioBook, OfflineAudioChapter, OfflineAudioProgress };

let indexSnapshot: OfflineAudioBook[] | null = null;
let progressSnapshot: Record<string, OfflineAudioProgress> | null = null;
const progress = new Map<string, OfflineAudioProgress>();
const controllers = new Map<string, AbortController>();
const listeners = new Set<() => void>();

function notify(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function loadIndex(): OfflineAudioBook[] {
  try {
    const raw = localStorage.getItem(INDEX_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function getIndex(): OfflineAudioBook[] {
  if (!indexSnapshot) indexSnapshot = loadIndex();
  return indexSnapshot;
}

function writeIndex(entries: OfflineAudioBook[]): void {
  indexSnapshot = entries;
  try {
    localStorage.setItem(INDEX_KEY, JSON.stringify(entries));
  } catch {
    // quota or private mode: this session still sees the in-memory snapshot
  }
  notify();
}

function upsert(entry: OfflineAudioBook): void {
  writeIndex(getIndex().filter((item) => item.key !== entry.key).concat(entry));
}

function findEntry(key: string): OfflineAudioBook | null {
  return getIndex().find((item) => item.key === key) || null;
}

function report(state: OfflineAudioProgress): void {
  progress.set(state.key, state);
  progressSnapshot = null;
  notify();
}

export function readOfflineAudioIndex(): OfflineAudioBook[] {
  return getIndex();
}

export function useOfflineAudioBooks(): OfflineAudioBook[] {
  return useSyncExternalStore(subscribe, getIndex, getIndex);
}

function getProgress(): Record<string, OfflineAudioProgress> {
  if (!progressSnapshot) progressSnapshot = Object.fromEntries(progress);
  return progressSnapshot;
}

export function useOfflineAudioProgress(): Record<string, OfflineAudioProgress> {
  return useSyncExternalStore(subscribe, getProgress, getProgress);
}

/**
 * Where to play chapter `n` from, if the phone has it — the reader's fast path.
 * Synchronous on purpose: `playFrom` decides before it awaits anything.
 */
export function offlineAudioChapter(
  path: string,
  n: number,
  voice = "",
  q = AUDIO_QUALITY,
): { url: string; metaUrl: string; q: number } | null {
  const entry = findEntry(audioKey(path, voice, q));
  if (!entry || !hasChapter(entry, n)) return null;
  return {
    url: offlineChapterUrl(path, n, voice, q),
    metaUrl: offlineMetaUrl(path, n, voice, q),
    q,
  };
}

/** The cached timeline request for a chapter, or null when it is not stored. */
export function offlineAudioMetaUrl(
  path: string,
  n: number,
  voice = "",
  q = AUDIO_QUALITY,
): string | null {
  const hit = offlineAudioChapter(path, n, voice, q);
  return hit ? hit.metaUrl : null;
}

export function cancelAudioDownload(path: string): void {
  controllers.get(path)?.abort();
}

function abortError(): DOMException {
  return new DOMException("cancelled", "AbortError");
}

function toResult(error: unknown): { ok: boolean; cancelled?: boolean; error?: string } {
  if (error && typeof error === "object" && (error as { name?: string }).name === "AbortError") {
    return { ok: false, cancelled: true };
  }
  return { ok: false, error: error instanceof Error ? error.message : String(error) };
}

async function getJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return (await response.json()) as T;
}

type Manifest = {
  chapters: Array<{ n: number; bytes: number; ready?: boolean }>;
  total: number;
  bytes: number;
  q: number;
};

type PackRow = { n: number; bytes: number };

/**
 * Download a chapter range, building server-side on demand.
 *
 * A whole book takes ~1 h to encode (each chapter is an ffmpeg pass) and 0.6 GB
 * to move, so this is deliberately resumable: the index holds finished chapters,
 * `from`/`to` describe the range, and an interrupted run picks up where it was.
 */
export async function downloadBookAudio(
  path: string,
  name: string,
  options: {
    voice?: string | null;
    q?: number;
    from?: number;
    to?: number;
    /** chapter count from the reader's own meta, used when the manifest is empty */
    chapters?: number;
  } = {},
): Promise<{ ok: boolean; cancelled?: boolean; error?: string }> {
  if (controllers.has(path)) return { ok: false, error: "already-downloading" };
  if (typeof caches === "undefined") return { ok: false, error: "cache-api-unavailable" };
  const voice = options.voice || "";
  const q = options.q || AUDIO_QUALITY;
  const key = audioKey(path, voice, q);
  const controller = new AbortController();
  controllers.set(path, controller);
  try {
    return await runDownload(path, name, key, voice, q, options, controller.signal);
  } catch (error) {
    return toResult(error);
  } finally {
    controllers.delete(path);
    if (progress.delete(key)) {
      progressSnapshot = null;
      notify();
    }
  }
}

async function runDownload(
  path: string,
  name: string,
  key: string,
  voice: string,
  q: number,
  options: { from?: number; to?: number; chapters?: number },
  signal: AbortSignal,
): Promise<{ ok: boolean; cancelled?: boolean; error?: string }> {
  const cache = await caches.open(CACHE_NAME);
  const manifest = await getJson<Manifest>(offlineManifestUrl(path, voice, q), signal)
    .catch(() => null);
  const total = manifest?.total || options.chapters || 0;
  if (!total) return { ok: false, error: "no-chapters" };
  const from = Math.max(1, options.from || 1);
  const to = Math.min(total, options.to || total);
  if (to < from) return { ok: false, error: "empty-range" };

  let entry: OfflineAudioBook = findEntry(key) || {
    key,
    path,
    voice,
    q,
    chapters: [],
    bytes: 0,
    at: Date.now(),
    complete: false,
  };
  if (entry.path !== path) entry = { ...entry, path, voice, q };

  const wanted = (manifest?.chapters || [])
    .map((row) => row.n)
    .filter((n) => n >= from && n <= to);
  const range = wanted.length ? wanted : Array.from({ length: to - from + 1 }, (_, i) => from + i);
  const state = (extra: Partial<OfflineAudioProgress>): OfflineAudioProgress => {
    const have = entry.chapters.filter((item) => item.n >= from && item.n <= to).length;
    return {
      key,
      done: have,
      total: range.length,
      bytes: entry.bytes,
      pct: range.length ? Math.round((have / range.length) * 100) : 0,
      building: true,
      chaptersDone: have,
      chaptersTotal: range.length,
      ...extra,
    };
  };
  report(state({}));

  // Start the background builder first: it is the slow half (~25 s per chapter)
  // and the download follows it chapter by chapter.
  let job: { state: string; done?: number; error?: string | null } | null = null;
  const requested = await fetch(apiUrl("/api/tts/offline/build"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, voice, q, from, to, name }),
    signal,
  }).catch(() => null);
  const direct = !requested || !requested.ok;

  const downloadChapter = async (row: PackRow): Promise<void> => {
    if (signal.aborted) throw abortError();
    const url = offlineChapterUrl(path, row.n, voice, q);
    const metaUrl = offlineMetaUrl(path, row.n, voice, q);
    if (await cache.match(url)) {
      // Bytes already here (a previous run crashed before writing the index):
      // finish the job instead of downloading again.
      if (!(await cache.match(metaUrl))) {
        const meta = await fetch(metaUrl, { signal });
        if (!meta.ok) return;
        await cache.put(metaUrl, meta);
      }
      entry = withChapter(entry, { n: row.n, bytes: row.bytes, urls: [url, metaUrl] });
      upsert(entry);
      report(state({}));
      return;
    }
    const response = await fetch(url, { signal });
    if (!response.ok) return; // a chapter that never renders stays "missing"
    const bytes = await response.arrayBuffer();
    await cache.put(url, new Response(bytes, { status: 200, headers: { "Content-Type": "audio/ogg" } }));
    const meta = await fetch(metaUrl, { signal });
    // Without its timeline the pack cannot be played: leave it out of the index
    // so the next run finishes it (the bytes above are kept).
    if (!meta.ok) return;
    await cache.put(metaUrl, new Response(await meta.text(), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }));
    entry = withChapter(entry, { n: row.n, bytes: bytes.byteLength, urls: [url, metaUrl] });
    entry = { ...entry, at: Date.now() };
    upsert(entry);
    report(state({}));
  };

  const drain = async (rows: PackRow[]): Promise<void> => {
    const pending = rows.filter((row) => !hasChapter(entry, row.n));
    let next = 0;
    const worker = async (): Promise<void> => {
      while (next < pending.length) {
        const row = pending[next];
        next += 1;
        if (signal.aborted) throw abortError();
        await downloadChapter(row);
      }
    };
    await Promise.all(Array.from({ length: Math.min(CONCURRENCY, pending.length) }, worker));
  };

  let failure: unknown = null;
  try {
    if (direct) {
      // No builder (old server): each chapter request builds synchronously.
      const rows = range.map((n) => ({ n, bytes: 0 }));
      await drain(rows);
    } else {
      for (;;) {
        if (signal.aborted) throw abortError();
        const packs = await getJson<{ chapters: PackRow[] }>(offlinePacksUrl(path, voice, q), signal)
          .catch(() => null);
        await drain(packs?.chapters || []);
        const missing = range.filter((n) => !hasChapter(entry, n));
        if (!missing.length) break;
        job = await getJson<{ state: string; error?: string | null }>(
          offlineStatusUrl(path, voice, q), signal,
        ).catch(() => null);
        // "idle": the server has no such job any more (it restarted mid-build).
        const settled = !job || ["done", "stopped", "error", "idle"].includes(job.state);
        if (settled) {
          // Builder finished (or never ran): take whatever exists, then stop.
          const final = await getJson<{ chapters: PackRow[] }>(offlinePacksUrl(path, voice, q), signal)
            .catch(() => null);
          await drain(final?.chapters || []);
          if (job?.state === "error" && job.error) failure = new Error(job.error);
          break;
        }
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
      }
    }
  } catch (error) {
    failure = error;
  }

  const { done, total: expected } = downloadProgress(
    { chapters: range.map((n) => ({ n })) },
    entry.chapters,
  );
  const complete = done >= expected;
  entry = { ...entry, complete, at: Date.now() };
  upsert(entry);
  progress.delete(key);
  progressSnapshot = null;
  notify();
  if (failure !== null) return toResult(failure);
  return complete ? { ok: true } : { ok: false, error: job?.error || "incomplete" };
}

/** Drop a book's packs: cache entries first, then the index record. */
export async function removeBookAudio(
  path: string,
  voice = "",
  q = AUDIO_QUALITY,
): Promise<void> {
  const key = audioKey(path, voice, q);
  const entry = findEntry(key);
  try {
    const cache = await caches.open(CACHE_NAME);
    await Promise.all(chapterUrls(entry).map((url) => cache.delete(url).catch(() => false)));
  } catch {
    // cache unavailable — the index entry still goes away
  }
  writeIndex(getIndex().filter((item) => item.key !== key));
}

/** Total bytes of every downloaded pack on this device. */
export function offlineAudioBytes(): number {
  return getIndex().reduce((sum, entry) => sum + (entry.bytes || 0), 0);
}
