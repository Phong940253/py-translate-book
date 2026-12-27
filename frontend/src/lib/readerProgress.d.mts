/** Types for `readerProgress.mjs` — plain JS so `node --test` can import it. */
import type { ReadingStats } from "./readingStatsCore";

export const DEFAULT_CHARS_PER_MINUTE: number;

export function scrollRatio(metrics: {
  scrollTop: number;
  scrollHeight: number;
  clientHeight: number;
}): number;

export function bookPercent(input: { ch: number; total: number; scroll?: number }): number;

export function charsPerMinute(
  stats: ReadingStats | null | undefined,
  path: string,
  chapter: number | null,
  chars: number,
): number;

export function medianChapterSeconds(
  stats: ReadingStats | null | undefined,
  path: string,
): number | null;

export function chapterEtaSeconds(input: {
  chars: number;
  stats?: ReadingStats | null;
  path: string;
  chapter: number | null;
}): number | null;

export function bookEtaSeconds(input: {
  ch: number;
  total: number;
  chars: number;
  /** Length of the open chapter, the one the measured seconds belong to. */
  chapterChars?: number;
  stats?: ReadingStats | null;
  path: string;
  chapter: number | null;
}): number | null;

export type ChapterMark = "done" | "started";

export function chapterMarks(
  stats: ReadingStats | null | undefined,
  path: string,
): Record<number, ChapterMark>;

export function nextUnreadChapter(
  marks: Record<number, ChapterMark>,
  from: number | null,
  total: number,
): number | null;

export function parseNightWindow(spec: string | null | undefined): { start: number; end: number } | null;

export function inNightWindow(spec: string | null | undefined, date?: Date): boolean;

export function effectivePageTheme(
  settings: { pageTheme?: string; autoNight?: string } | null | undefined,
  date?: Date,
): string;
