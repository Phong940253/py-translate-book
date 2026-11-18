// Reading statistics: the daily chart scale and the per-book/per-chapter
// breakdown the statistics tab shows.
import test from "node:test";
import assert from "node:assert/strict";

const core = await import("../src/lib/readingStatsCore.mjs");

const T0 = new Date("2024-05-20T12:00:00").getTime();
const book = { path: "a.epub", title: "Sách A", author: "ai đó", totalChapters: 10 };

function fresh() {
  return core.emptyStats();
}

test("reading seconds land on the day, the book and the chapter", () => {
  const stats = fresh();
  core.applyReading(stats, { ...book, seconds: 30, chapter: 3 }, T0);
  core.applyReading(stats, { ...book, seconds: 20, chapter: 3 }, T0 + 15_000);
  core.applyReading(stats, { ...book, seconds: 10, chapter: 4 }, T0 + 30_000);

  assert.equal(stats.days["2024-05-20"].seconds, 60);
  assert.equal(stats.books["a.epub"].seconds, 60);
  assert.equal(stats.books["a.epub"].lastChapter, 4);
  assert.equal(stats.chapters["a.epub"]["3"].seconds, 50);
  assert.equal(stats.chapters["a.epub"]["4"].seconds, 10);
});

test("one tick can add at most MAX_SECONDS_PER_TICK (a tab left open)", () => {
  const stats = fresh();
  core.applyReading(stats, { ...book, seconds: 3600, chapter: 1 }, T0);
  assert.equal(stats.days["2024-05-20"].seconds, core.MAX_SECONDS_PER_TICK);
});

test("a session and a chapter visit are counted once each", () => {
  const stats = fresh();
  core.applySession(stats, book, T0);
  core.applySession(stats, book, T0);
  core.applyChapterRead(stats, "a.epub", T0);
  core.markChapterVisit(stats, "a.epub", 2, T0);
  core.markChapterVisit(stats, "a.epub", 2, T0 + 1);

  assert.equal(stats.days["2024-05-20"].sessions, 2);
  assert.equal(stats.books["a.epub"].sessions, 2);
  assert.equal(stats.books["a.epub"].chapters, 1);
  assert.equal(stats.chapters["a.epub"]["2"].visits, 2);
});

test("a v1 payload (no chapter map) still loads", () => {
  const stats = core.normalizeStats({
    version: 1,
    days: { "2024-05-19": { seconds: 600, sessions: 1, chapters: 2, books: ["a.epub"] } },
    books: { "a.epub": { ...book, seconds: 600, sessions: 1, chapters: 2, lastChapter: 2, firstReadAt: T0, lastReadAt: T0 } },
  });
  assert.equal(stats.version, 2);
  assert.equal(stats.days["2024-05-19"].seconds, 600);
  assert.deepEqual(stats.chapters, {});
});

test("an unknown payload shape is discarded instead of crashing the page", () => {
  assert.deepEqual(core.normalizeStats(null), core.emptyStats());
  assert.deepEqual(core.normalizeStats({ version: 99 }), core.emptyStats());
});

test("the day window is zero-filled and oldest first", () => {
  const stats = fresh();
  core.applyReading(stats, { ...book, seconds: 30, chapter: 1 }, T0);
  const days = core.dayWindow(stats, 3, T0);
  assert.deepEqual(days.map((day) => day.key), ["2024-05-18", "2024-05-19", "2024-05-20"]);
  assert.deepEqual(days.map((day) => day.value.seconds), [0, 0, 30]);
});

test("totals, best day and streak ignore empty days", () => {
  const stats = fresh();
  const day = 24 * 3600 * 1000;
  // Five ticks of 60 s (the per-tick cap) on the busiest day.
  for (let tick = 0; tick < 5; tick += 1) {
    core.applyReading(stats, { ...book, seconds: 60, chapter: 1 }, T0 - 2 * day + tick * 1000);
  }
  core.applyReading(stats, { ...book, seconds: 60, chapter: 2 }, T0 - day);
  core.applyReading(stats, { ...book, seconds: 60, chapter: 3 }, T0);
  core.applyReading(stats, { ...book, seconds: 60, chapter: 3 }, T0 + 15_000);

  const days = core.dayWindow(stats, 7, T0);
  assert.equal(core.totals(days).seconds, 480);
  assert.equal(core.bestDay(days).value.seconds, 300);
  assert.equal(core.streakDays(stats, T0), 3);
  // A gap breaks the streak.
  const gapped = fresh();
  core.applyReading(gapped, { ...book, seconds: 60, chapter: 1 }, T0 - 3 * day);
  core.applyReading(gapped, { ...book, seconds: 60, chapter: 1 }, T0);
  assert.equal(core.streakDays(gapped, T0), 1);
});

test("a streak survives a day that has not been read yet", () => {
  const stats = fresh();
  const day = 24 * 3600 * 1000;
  core.applyReading(stats, { ...book, seconds: 600, chapter: 1 }, T0 - day);
  core.applyReading(stats, { ...book, seconds: 600, chapter: 1 }, T0 - 2 * day);
  assert.equal(core.streakDays(stats, T0), 2);
});

test("book summaries carry a share of the total and per-chapter average", () => {
  const stats = fresh();
  core.applyReading(stats, { ...book, seconds: 60, chapter: 1 }, T0);
  core.applyReading(stats, { ...book, seconds: 20, chapter: 1 }, T0);
  core.applyChapterRead(stats, "a.epub", T0);
  const other = { path: "b.epub", title: "Sách B", author: null, totalChapters: 5 };
  core.applyReading(stats, { ...other, seconds: 20, chapter: 1 }, T0);

  const books = core.bookSummaries(stats);
  assert.equal(books.length, 2);
  const a = books.find((entry) => entry.path === "a.epub");
  const b = books.find((entry) => entry.path === "b.epub");
  assert.equal(a.percent, 80);
  assert.equal(b.percent, 20);
  assert.equal(a.secondsPerChapter, 80);       // one chapter read, 80 s
  assert.equal(a.chaptersTracked, 1);
});

test("chapter rows are ordered, share-scaled and percentage-based", () => {
  const stats = fresh();
  core.applyReading(stats, { ...book, seconds: 40, chapter: 2 }, T0);
  core.applyReading(stats, { ...book, seconds: 20, chapter: 1 }, T0);
  core.markChapterVisit(stats, "a.epub", 1, T0);

  const rows = core.chapterRows(stats, "a.epub");
  assert.deepEqual(rows.map((row) => row.chapter), [1, 2]);
  assert.equal(rows[1].percent, 67);
  assert.equal(rows[1].share, 1);
  assert.equal(rows[0].visits, 1);
  assert.deepEqual(core.chapterRows(stats, "missing.epub"), []);
});

test("chartScale gives round tick labels above the tallest bar", () => {
  const scale = core.chartScale(0);
  assert.ok(scale.top >= 1);
  assert.equal(scale.ticks.length, 4);
  // Rendered top-down: the first label is the maximum, the last is zero.
  assert.equal(scale.ticks[0].value, scale.top);
  assert.equal(scale.ticks[3].value, 0);

  for (const seconds of [45, 90, 200, 1000, 1500, 5000, 20000]) {
    const scaled = core.chartScale(seconds);
    assert.ok(scaled.top >= seconds, `${scaled.top} must cover ${seconds}`);
    assert.ok(scaled.top <= seconds * 2 + 1, `top ${scaled.top} too far above ${seconds}`);
    // Every label is a duration, never a bare number.
    assert.ok(
      scaled.ticks.every((tick) => /phút|giờ|g \d+p/.test(tick.label)),
      scaled.ticks.map((t) => t.label).join(","),
    );
    // Round labels only: every tick is a multiple of the chosen step.
    assert.ok(
      scaled.ticks.every((tick) => tick.value % scaled.step === 0),
      `ticks ${scaled.ticks.map((t) => t.value).join(",")} are not multiples of ${scaled.step}`,
    );
  }
});

test("labels are thinned out but always keep the last day", () => {
  assert.deepEqual(core.labelIndices(7, 8), [0, 1, 2, 3, 4, 5, 6]);
  const thirty = core.labelIndices(30, 8);
  assert.equal(thirty.at(-1), 29);
  assert.ok(thirty.length <= 8, `${thirty.length} labels`);
  assert.equal(core.labelIndices(0, 8).length, 0);
});

test("durations read as minutes and hours", () => {
  assert.equal(core.formatDuration(0), "0 phút");
  assert.equal(core.formatDuration(95), "2 phút");
  assert.equal(core.formatDuration(3600), "1 giờ");
  assert.equal(core.formatDuration(5400), "1g 30p");
  assert.equal(core.formatClock(90), "1:30");
  assert.equal(core.formatClock(3670), "1:01:10");
});

test("another device's totals are folded in without counting a minute twice", () => {
  const stats = fresh();
  core.applyReading(stats, { ...book, seconds: 600, chapter: 2 }, T0);

  // The server aggregate already includes this browser, so the same 600 must not
  // become 1200 when another device reports 700 for the same day.
  const merged = core.mergeReadingStats(stats, {
    days: { [core.dayKey(T0)]: 700, "2024-05-19": 300 },
    books: { "a.epub": { title: "Sách A", seconds: 700, chapters: 2 }, "b.epub": { title: "Sách B", seconds: 300 } },
  });

  assert.equal(merged.days[core.dayKey(T0)].seconds, 700, "same day takes the larger total");
  assert.equal(merged.days["2024-05-19"].seconds, 300, "a day only the other device has is added");
  assert.equal(merged.books["a.epub"].seconds, 700);
  assert.equal(merged.books["b.epub"].seconds, 300);
  assert.equal(core.totals([{ key: "x", value: merged.days[core.dayKey(T0)] }]).seconds, 700);
  // A local total larger than the remote one wins (the server lagged behind).
  const later = { days: {}, books: {}, sessions: 0, seconds: 900 };
  const kept = core.mergeReadingStats(
    { ...stats, books: { ...stats.books, "a.epub": { ...stats.books["a.epub"], seconds: 900 } } },
    { days: { [core.dayKey(T0)]: 100 }, books: { "a.epub": { seconds: 100 } } },
  );
  assert.equal(kept.books["a.epub"].seconds, 900);
  void later;
});
