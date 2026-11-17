// localStorage wrapper around lib/readingStatsCore.mjs (the pure logic lives
// there so node:test can exercise it without a browser).
import {
  applyChapterRead,
  applyReading,
  applySession,
  emptyStats,
  markChapterVisit as applyVisit,
  normalizeStats,
  type ChapterStat,
  type ReadingBook,
  type ReadingDay,
  type ReadingInput,
  type ReadingStats,
  type SessionBook,
} from "./readingStatsCore.mjs";

export type { ChapterStat, ReadingBook, ReadingDay, ReadingInput, ReadingStats, SessionBook };

const STORAGE_KEY = "v2.readingStats";

function load(): ReadingStats {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    return normalizeStats(raw) ?? emptyStats();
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

function mutate(mutator: (stats: ReadingStats, now: number) => unknown) {
  const stats = load();
  mutator(stats, Date.now());
  save(stats);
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

export function clearReadingStats() {
  try {
    localStorage.removeItem(STORAGE_KEY);
  } catch {
    // ignore private mode
  }
}

export {
  bestDay,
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
