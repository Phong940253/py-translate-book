// Reading progress, time left and "what have I read" — pure functions, so
// node:test can exercise them without a browser (the same arrangement as
// lib/readingStatsCore.mjs and lib/ttsTimeline.mjs).
//
// Two different percentages used to be confused with each other. `pos.pct` is
// the chapter share of the book and moves in 0.13 % steps on a 768-chapter
// novel, so it says nothing about where the reader is on the page. The number
// this module computes adds the scroll offset inside the chapter, which is what
// the header shows and what the bar is scaled by.

/** Vietnamese reading pace, characters per minute. Used until this book has
 *  measured its own (a chapter with at least a minute of real reading time). */
export const DEFAULT_CHARS_PER_MINUTE = 1000;

/** How far through the document the reader is, 0…1. */
export function scrollRatio({ scrollTop, scrollHeight, clientHeight }) {
  const span = Number(scrollHeight) - Number(clientHeight);
  if (!Number.isFinite(span) || span <= 0) return 0;
  const value = Number(scrollTop) / span;
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

/** Percent of the whole book, chapter plus the place inside it.
 *
 *  `scroll` is clamped below 1 so the last page of a chapter does not read as
 *  "chapter + 1", which would show 100 % at the start of the final chapter. */
export function bookPercent({ ch, total, scroll = 0 }) {
  const chapters = Number(total) || 0;
  if (chapters <= 0) return 0;
  const at = Math.min(0.999, Math.max(0, Number(scroll) || 0));
  const within = ((Number(ch) || 1) - 1 + at) / chapters;
  return Math.round(Math.min(1, Math.max(0, within)) * 1000) / 10;
}

/** Characters per minute for this reader on this book. Falls back to the
 *  default until a chapter has a minute of measured time — a 5-second visit
 *  would otherwise claim an absurd speed. */
export function charsPerMinute(stats, path, chapter, chars) {
  const seconds = Number(stats?.chapters?.[path]?.[String(chapter)]?.seconds) || 0;
  const size = Number(chars) || 0;
  if (seconds >= 60 && size > 0) {
    const rate = size / (seconds / 60);
    // Outside this band the number is not a reading speed: it is a stale
    // chapter stat, a book of images, or a tab that was open all night.
    if (rate >= 300 && rate <= 3000) return rate;
  }
  return DEFAULT_CHARS_PER_MINUTE;
}

/** Median seconds spent per chapter — the honest number for "time left in the
 *  book", because chapters are not equally long. Needs three chapters. */
export function medianChapterSeconds(stats, path) {
  const chapterMap = stats?.chapters?.[path];
  if (!chapterMap) return null;
  const values = Object.values(chapterMap)
    .map((row) => Number(row?.seconds) || 0)
    .filter((seconds) => seconds >= 30)
    .sort((a, b) => a - b);
  if (values.length < 3) return null;
  const middle = Math.floor(values.length / 2);
  return values.length % 2 ? values[middle] : (values[middle - 1] + values[middle]) / 2;
}

/** Seconds left in the open chapter. */
export function chapterEtaSeconds({ chars, stats, path, chapter }) {
  const size = Number(chars) || 0;
  if (size <= 0) return null;
  const speed = charsPerMinute(stats, path, chapter, size);
  return Math.round((size / speed) * 60);
}

/** Seconds left in the book, counting this chapter as still unread from where
 *  the reader is. Prefers the median measured chapter; before that, the book's
 *  own average chapter length. */
export function bookEtaSeconds({ ch, total, chars, chapterChars, stats, path, chapter }) {
  const chapters = Number(total) || 0;
  const now = Number(ch) || 0;
  if (chapters <= 0 || now <= 0 || now > chapters) return null;
  const remaining = chapters - now + 1;
  const median = medianChapterSeconds(stats, path);
  if (median) return Math.round(remaining * median);
  const size = Number(chars) || 0;
  if (size <= 0) return null;
  const average = size / chapters;
  // The measured seconds are this chapter's, so its own length goes with them:
  // the whole book over one chapter's time was out of range on every real book,
  // and the reader's own speed was never used.
  const speed = charsPerMinute(stats, path, chapter, chapterChars);
  return Math.round(((average * remaining) / speed) * 60);
}

/** Which chapters the reader has been in, keyed by chapter number.
 *  `done` needs a minute of reading; a visit alone is `started`. */
export function chapterMarks(stats, path) {
  const chapterMap = stats?.chapters?.[path] || {};
  const marks = {};
  for (const [key, row] of Object.entries(chapterMap)) {
    const ch = Number(key);
    if (!Number.isFinite(ch) || ch <= 0) continue;
    const seconds = Number(row?.seconds) || 0;
    const visits = Number(row?.visits) || 0;
    if (seconds >= 60) marks[ch] = "done";
    else if (visits > 0) marks[ch] = "started";
  }
  return marks;
}

/** The first chapter not marked `done`, skipping the one being read. */
export function nextUnreadChapter(marks, from, total) {
  const chapters = Number(total) || 0;
  if (chapters <= 0) return null;
  for (let ch = 1; ch <= chapters; ch += 1) {
    if (ch === Number(from)) continue;
    if (marks?.[ch] !== "done") return ch;
  }
  return null;
}

/** `"22-6"` → `{start: 22, end: 6}`; `"off"`/garbage → null. */
export function parseNightWindow(spec) {
  const match = /^\s*(\d{1,2})\s*-\s*(\d{1,2})\s*$/.exec(String(spec || ""));
  if (!match) return null;
  const start = Number(match[1]);
  const end = Number(match[2]);
  if (!(start >= 0 && start <= 23 && end >= 0 && end <= 23) || start === end) return null;
  return { start, end };
}

/** Is `date` inside the window? Handles windows that cross midnight. */
export function inNightWindow(spec, date = new Date()) {
  const window = parseNightWindow(spec);
  if (!window) return false;
  const hour = date.getHours();
  if (window.start < window.end) return hour >= window.start && hour < window.end;
  return hour >= window.start || hour < window.end;
}

/** Themes a night window is allowed to darken. `black` and `custom` are already
 *  what the reader chose; overriding them would be rude. */
const DAYLIGHT_THEMES = new Set(["app", "light", "sepia", "deep-yellow"]);

/** The page theme that is actually applied right now. */
export function effectivePageTheme(settings, date = new Date()) {
  const chosen = settings?.pageTheme || "app";
  if (!settings?.autoNight || settings.autoNight === "off") return chosen;
  if (!DAYLIGHT_THEMES.has(chosen)) return chosen;
  return inNightWindow(settings.autoNight, date) ? "dark" : chosen;
}
