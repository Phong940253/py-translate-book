// Progress, time left, read marks and the night window are pure functions of
// the stats object, so they can be tested without a browser.
import test from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_CHARS_PER_MINUTE,
  bookEtaSeconds,
  bookPercent,
  chapterEtaSeconds,
  chapterMarks,
  charsPerMinute,
  effectivePageTheme,
  inNightWindow,
  medianChapterSeconds,
  nextUnreadChapter,
  parseNightWindow,
  scrollRatio,
} from "../src/lib/readerProgress.mjs";

const PATH = "/books/a.translated.epub";

function statsWith(chapters) {
  return { version: 2, days: {}, books: {}, chapters: { [PATH]: chapters } };
}

test("the scroll ratio is the share of the scrollable span, never outside 0…1", () => {
  assert.equal(scrollRatio({ scrollTop: 0, scrollHeight: 1000, clientHeight: 500 }), 0);
  assert.equal(scrollRatio({ scrollTop: 500, scrollHeight: 1000, clientHeight: 500 }), 1);
  assert.equal(scrollRatio({ scrollTop: 250, scrollHeight: 1000, clientHeight: 500 }), 0.5);
  // A chapter shorter than the viewport has nothing to scroll: 0, not NaN.
  assert.equal(scrollRatio({ scrollTop: 0, scrollHeight: 400, clientHeight: 500 }), 0);
  assert.equal(scrollRatio({ scrollTop: 999, scrollHeight: 1000, clientHeight: 500 }), 1);
  assert.equal(scrollRatio({ scrollTop: Number.NaN, scrollHeight: 1000, clientHeight: 500 }), 0);
});

test("the book percentage includes the place inside the chapter", () => {
  assert.equal(bookPercent({ ch: 1, total: 768, scroll: 0 }), 0);
  assert.equal(bookPercent({ ch: 1, total: 768, scroll: 0.5 }), 0.1);
  assert.equal(bookPercent({ ch: 384, total: 768, scroll: 0 }), 49.9);
  assert.equal(bookPercent({ ch: 768, total: 768, scroll: 1 }), 100);
  // The last page of a chapter must not read as the next one.
  assert.equal(bookPercent({ ch: 768, total: 768, scroll: 0.999 }), 100);
  assert.equal(bookPercent({ ch: 767, total: 768, scroll: 1 }), 99.9);
  assert.equal(bookPercent({ ch: 1, total: 0, scroll: 0 }), 0);
});

test("reading speed comes from a measured chapter, else from the default", () => {
  const measured = statsWith({ 12: { seconds: 600, visits: 1 } });
  // 10 000 characters in 10 minutes
  assert.equal(charsPerMinute(measured, PATH, 12, 10_000), 1000);
  // A 5-second visit is not a speed measurement.
  const brief = statsWith({ 12: { seconds: 5, visits: 1 } });
  assert.equal(charsPerMinute(brief, PATH, 12, 10_000), DEFAULT_CHARS_PER_MINUTE);
  // Nor is a number outside the plausible band (images, a stale stat).
  const absurd = statsWith({ 12: { seconds: 600, visits: 1 } });
  assert.equal(charsPerMinute(absurd, PATH, 12, 4_000_000), DEFAULT_CHARS_PER_MINUTE);
  assert.equal(charsPerMinute(null, PATH, 1, 5000), DEFAULT_CHARS_PER_MINUTE);
});

test("time left in a chapter and in the book are estimates, not promises", () => {
  assert.equal(chapterEtaSeconds({ chars: 11_000, path: PATH, chapter: 3 }), 660);
  assert.equal(chapterEtaSeconds({ chars: 0, path: PATH, chapter: 3 }), null);

  // A chapter of 11 200 characters at 1000 chars/min = 11.2 min ≈ 672 s.
  const book = (chapters, ch) => bookEtaSeconds({
    ch,
    total: 100,
    chars: 1_120_000,
    stats: statsWith(chapters),
    path: PATH,
    chapter: ch,
  });
  // Before there is a distribution to trust: average chapter × chapters left.
  assert.equal(bookEtaSeconds({ ch: 1, total: 100, chars: 0, path: PATH, chapter: 1 }), null);
  // 1 120 000 chars / 100 chapters = 11 200 chars each, 100 chapters left.
  assert.equal(book({ 1: { seconds: 400, visits: 1 } }, 1), 67_200);
  // Three measured chapters: the median, so one slow chapter cannot inflate it.
  const median = book(
    { 1: { seconds: 400 }, 2: { seconds: 700 }, 3: { seconds: 480 } },
    1,
  );
  assert.equal(median, 480 * 100);
  assert.equal(medianChapterSeconds(statsWith({ 1: { seconds: 400 }, 2: { seconds: 700 }, 3: { seconds: 480 } }), PATH), 480);
  assert.equal(medianChapterSeconds(statsWith({ 1: { seconds: 400 } }), PATH), null);
});

test("read marks come from the per-chapter stats the reader already keeps", () => {
  const marks = chapterMarks(statsWith({
    1: { seconds: 300, visits: 1 },
    2: { seconds: 20, visits: 1 },
    3: { seconds: 0, visits: 0 },
  }), PATH);
  assert.deepEqual(marks, { 1: "done", 2: "started" });
  assert.deepEqual(chapterMarks(null, PATH), {});
  // "Continue" must not offer the chapter that is already open.
  assert.equal(nextUnreadChapter({ 1: "done", 2: "started" }, 2, 5), 3);
  assert.equal(nextUnreadChapter({ 1: "done" }, 2, 3), 3);
  assert.equal(nextUnreadChapter({ 1: "done", 2: "done" }, 2, 2), null);
});

test("the night window survives midnight and ignores garbage", () => {
  assert.deepEqual(parseNightWindow("22-6"), { start: 22, end: 6 });
  assert.deepEqual(parseNightWindow("19 - 7"), { start: 19, end: 7 });
  assert.equal(parseNightWindow("off"), null);
  assert.equal(parseNightWindow("22-22"), null);
  assert.equal(parseNightWindow("24-6"), null);
  assert.equal(parseNightWindow(undefined), null);

  const at = (hour) => new Date(2024, 0, 1, hour, 30);
  assert.equal(inNightWindow("22-6", at(23)), true);
  assert.equal(inNightWindow("22-6", at(2)), true);
  assert.equal(inNightWindow("22-6", at(6)), false);
  assert.equal(inNightWindow("22-6", at(12)), false);
  assert.equal(inNightWindow("19-7", at(18)), false);
  assert.equal(inNightWindow("off", at(23)), false);
});

test("the night window darkens a light page and leaves a chosen dark one alone", () => {
  const night = new Date(2024, 0, 1, 23, 0);
  const day = new Date(2024, 0, 1, 12, 0);
  assert.equal(effectivePageTheme({ pageTheme: "app", autoNight: "22-6" }, night), "dark");
  assert.equal(effectivePageTheme({ pageTheme: "sepia", autoNight: "22-6" }, night), "dark");
  assert.equal(effectivePageTheme({ pageTheme: "app", autoNight: "22-6" }, day), "app");
  // The reader already picked a dark page: overriding it would be rude.
  assert.equal(effectivePageTheme({ pageTheme: "black", autoNight: "22-6" }, night), "black");
  assert.equal(effectivePageTheme({ pageTheme: "custom", autoNight: "22-6" }, night), "custom");
  assert.equal(effectivePageTheme({ pageTheme: "app", autoNight: "off" }, night), "app");
  assert.equal(effectivePageTheme({ pageTheme: "app" }, night), "app");
});
