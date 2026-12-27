// localStorage wrapper around lib/readingStatsCore.mjs (the pure logic lives
// there so node:test can exercise it without a browser).
import { syncReadingStats } from "./api";
import {
  applyChapterRead,
  applyReading,
  applySession,
  emptyStats,
  markChapterVisit as applyVisit,
  normalizeStats,
  sanitizeStats,
  type ChapterStat,
  type ReadingBook,
  type ReadingDay,
  type ReadingInput,
  type ReadingStats,
  type SessionBook,
} from "./readingStatsCore.mjs";

export type { ChapterStat, ReadingBook, ReadingDay, ReadingInput, ReadingStats, SessionBook };

const STORAGE_KEY = "v2.readingStats";
const DEVICE_KEY = "v2.readingDevice";
/** Set while the server still holds totals this device has deleted. */
const CLEARED_KEY = "v2.readingStats.cleared";

function load(): ReadingStats {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    const stats = normalizeStats(raw) ?? emptyStats();
    // Outlier repair runs on every load (it is idempotent): chapters inflated by
    // the old idle bug are trimmed to the book's own fence, and the next push
    // replaces the inflated totals on the server.
    const { stats: clean, removed } = sanitizeStats(stats);
    if (removed.length) save(clean);
    return clean;
  } catch {
    return emptyStats();
  }
}

function save(stats: ReadingStats) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(stats));
  } catch {
    // Statistics are best-effort when storage is disabled or full.
  }
}

let pushTimer: number | null = null;

function mutate(mutator: (stats: ReadingStats, now: number) => unknown) {
  const stats = load();
  mutator(stats, Date.now());
  save(stats);
  schedulePush(stats);
}

/**
 * Sync is a background courtesy: the chart already renders from localStorage,
 * so a failed or slow POST must never block reading.
 */
function schedulePush(stats: ReadingStats) {
  if (pushTimer !== null) window.clearTimeout(pushTimer);
  pushTimer = window.setTimeout(() => {
    pushTimer = null;
    void pushReadingStats(stats);
  }, 2500);
}

export function readingDeviceId(): string {
  try {
    const existing = localStorage.getItem(DEVICE_KEY);
    if (existing) return existing;
    const created = (globalThis.crypto?.randomUUID?.() || `dev-${Date.now()}-${Math.random().toString(16).slice(2)}`).slice(0, 64);
    localStorage.setItem(DEVICE_KEY, created);
    return created;
  } catch {
    return "anonymous";
  }
}

/** The per-device aggregate the server stores: totals only, no chapter maps. */
export function readingAggregate(stats: ReadingStats = load()) {
  const days: Record<string, number> = {};
  for (const [key, day] of Object.entries(stats.days || {})) {
    const seconds = Number((day as { seconds?: number }).seconds) || 0;
    if (seconds > 0) days[key] = Math.round(seconds * 10) / 10;
  }
  const books: Record<string, { title: string; seconds: number; chapters: number; lastReadAt: number }> = {};
  for (const [path, book] of Object.entries(stats.books || {})) {
    const row = book as { title?: string; seconds?: number; chapters?: number; lastReadAt?: number };
    const seconds = Number(row.seconds) || 0;
    if (seconds <= 0) continue;
    books[path] = {
      title: row.title || path,
      seconds: Math.round(seconds * 10) / 10,
      chapters: Number(row.chapters) || 0,
      lastReadAt: Number(row.lastReadAt) || 0,
    };
  }
  return { device: readingDeviceId(), days, books };
}

function clearPending(): boolean {
  try {
    return localStorage.getItem(CLEARED_KEY) === "1";
  } catch {
    return false;
  }
}

export async function pushReadingStats(stats: ReadingStats = load()): Promise<void> {
  const { days, books } = readingAggregate(stats);
  // A device with nothing to say must not wipe what it sent before (a cleared
  // browser profile looks the same) — unless the user asked for exactly that.
  if (!Object.keys(days).length && !clearPending()) return;
  try {
    await syncReadingStats({ device: readingDeviceId(), days, books });
    localStorage.removeItem(CLEARED_KEY);
  } catch {
    // Offline is normal; the next tick retries.
  }
}

export function startReadingSession(book: SessionBook) {
  mutate((stats, now) => applySession(stats, book, now));
}

export function recordReading(input: ReadingInput) {
  mutate((stats, now) => applyReading(stats, input, now));
}

export function markChapterRead(path: string) {
  mutate((stats, now) => applyChapterRead(stats, path, now));
}

export function markChapterVisit(path: string, chapter: number) {
  mutate((stats, now) => applyVisit(stats, path, chapter, now));
}

export function getReadingStats(): ReadingStats {
  return load();
}

/** Delete this device's statistics, here and in the server's merged copy —
 *  otherwise the next visit merged them straight back in. Resolves once the
 *  server was asked; offline it is asked again with the next reading. */
export async function clearReadingStats(): Promise<void> {
  // A push queued seconds ago still carries the old totals.
  if (pushTimer !== null) window.clearTimeout(pushTimer);
  pushTimer = null;
  try {
    localStorage.removeItem(STORAGE_KEY);
    localStorage.setItem(CLEARED_KEY, "1");
  } catch {
    // ignore private mode
  }
  await pushReadingStats(emptyStats());
}

export {
  bestDay,
  mergeReadingStats,
  bookSummaries,
  chapterRows,
  chartScale,
  dayKey as readingDayKey,
  dayWindow,
  formatClock,
  formatDuration as formatReadingDuration,
  labelIndices,
  streakDays,
  totals,
} from "./readingStatsCore.mjs";
export type { BookSummary, ChapterRow, DayEntry } from "./readingStatsCore.mjs";
