// Typings for readingStatsCore.mjs (the module is plain JS so node:test can
// import it without a TypeScript step, like mediaController.mjs).

export type ReadingDay = {
  seconds: number;
  sessions: number;
  chapters: number;
  books: string[];
};

export type ReadingBook = {
  path: string;
  title: string;
  author: string | null;
  seconds: number;
  sessions: number;
  chapters: number;
  lastChapter: number;
  totalChapters: number;
  firstReadAt: number;
  lastReadAt: number;
};

export type ChapterStat = {
  seconds: number;
  visits: number;
  lastReadAt: number;
};

export type ReadingStats = {
  version: number;
  days: Record<string, ReadingDay>;
  books: Record<string, ReadingBook>;
  chapters: Record<string, Record<string, ChapterStat>>;
};

export type ReadingInput = {
  path: string;
  title: string;
  author?: string | null;
  seconds: number;
  chapter: number;
  totalChapters: number;
};

export type SessionBook = {
  path: string;
  title: string;
  author: string | null;
  totalChapters: number;
};

export type BookSummary = ReadingBook & {
  chaptersTracked: number;
  percent: number;
  secondsPerChapter: number;
};

export type ChapterRow = ChapterStat & {
  chapter: number;
  percent: number;
  share: number;
};

export type DayEntry = { key: string; value: ReadingDay };

export const VERSION: number;
export const MAX_SECONDS_PER_TICK: number;
export function emptyStats(): ReadingStats;
export function dayKey(timestamp: number): string;
export function normalizeStats(raw: unknown): ReadingStats;
export const SANITIZE_MIN_SAMPLE: number;
export function quantile(sorted: number[], q: number): number;
export function chapterFence(values: number[]): number;
export function sanitizeStats(stats: ReadingStats): {
  stats: ReadingStats;
  removed: Array<{ path: string; chapter: string; from: number; to: number }>;
};
export function applySession(stats: ReadingStats, book: SessionBook, now: number): ReadingStats;
export function applyReading(stats: ReadingStats, input: ReadingInput, now: number): ReadingStats;
export function applyChapterRead(stats: ReadingStats, path: string, now: number): ReadingStats;
export function markChapterVisit(stats: ReadingStats, path: string, chapter: number, now: number): ReadingStats;
export type RemoteReadingStats = {
  days: Record<string, number>;
  books: Record<string, { title?: string; seconds?: number; chapters?: number; lastReadAt?: number }>;
  devices?: number;
  updated?: number;
};

export function mergeReadingStats(stats: ReadingStats, remote: RemoteReadingStats | null | undefined): ReadingStats;
export function dayWindow(stats: ReadingStats, period: number, now?: number): DayEntry[];
export function totals(days: DayEntry[]): { seconds: number; sessions: number; chapters: number };
export function bestDay(days: DayEntry[]): DayEntry | null;
export function streakDays(stats: ReadingStats, now?: number): number;
export function bookSummaries(stats: ReadingStats): BookSummary[];
export function chapterRows(stats: ReadingStats, path: string): ChapterRow[];
export function formatDuration(seconds: number): string;
export function formatClock(seconds: number): string;
export function chartScale(maxSeconds: number, ticks?: number): { top: number; step: number; ticks: Array<{ value: number; label: string }> };
export function labelIndices(count: number, maxLabels: number): number[];
