import assert from "node:assert/strict";
import test from "node:test";

import { chapterFence, sanitizeStats } from "../src/lib/readingStatsCore.mjs";

const S = 60; // one minute, in seconds

function book(chapters, { daySeconds, bookSeconds } = {}) {
  const total = Object.values(chapters).reduce((sum, seconds) => sum + seconds, 0);
  return {
    version: 2,
    days: { "2026-11-18": { seconds: daySeconds ?? total, sessions: 1, chapters: 0, books: ["b"] } },
    books: { b: { path: "b", title: "B", seconds: bookSeconds ?? total, sessions: 1, chapters: Object.keys(chapters).length } },
    chapters: {
      b: Object.fromEntries(
        Object.entries(chapters).map(([n, seconds]) => [n, { seconds, visits: 1, lastReadAt: 0 }]),
      ),
    },
  };
}

test("the reported case: two chapters of 20+ minutes are trimmed, the rest is left alone", () => {
  const stats = book({
    1: 3 * S, 2: 4 * S, 3: 4 * S, 4: 3 * S, 5: 200, 6: 3 * S, 7: 24 * S, 8: 22 * S, 9: 4 * S,
  });
  const before = Object.fromEntries(
    Object.entries(stats.chapters.b).map(([n, value]) => [n, value.seconds]),
  );
  const { removed } = sanitizeStats(stats);
  assert.deepEqual(removed.map((r) => r.chapter).sort(), ["7", "8"]);
  for (const r of removed) assert.ok(r.to < 20 * S, "trimmed below the 20 minutes the user saw");
  // Every normal chapter keeps exactly the reading time it had.
  for (const n of ["1", "2", "3", "4", "5", "6", "9"]) {
    assert.equal(stats.chapters.b[n].seconds, before[n], `chapter ${n} is normal reading`);
  }
});

test("the seconds removed from a chapter leave the book and day totals", () => {
  const stats = book({ 1: 3 * S, 2: 4 * S, 3: 4 * S, 4: 3 * S, 5: 3 * S, 6: 30 * S });
  const before = stats.books.b.seconds;
  const { removed } = sanitizeStats(stats);
  const excess = removed.reduce((sum, r) => sum + (r.from - r.to), 0);
  assert.equal(stats.books.b.seconds, Math.round(before - excess));
  assert.ok(stats.days["2026-11-18"].seconds <= stats.books.b.seconds + 1);
});

test("a uniform book is not punished for being uniform", () => {
  // Every chapter 8 minutes: the IQR is 0, so an IQR-only fence would trim all
  // of them. The 2 × median rule must win here.
  const chapters = Object.fromEntries([1, 2, 3, 4, 5, 6].map((n) => [n, 8 * S]));
  assert.equal(sanitizeStats(book(chapters)).removed.length, 0);
});

test("a genuinely long chapter inside a long-chapter book survives", () => {
  const stats = book({ 1: 12 * S, 2: 13 * S, 3: 12 * S, 4: 14 * S, 5: 13 * S, 6: 20 * S });
  assert.equal(sanitizeStats(stats).removed.length, 0, "20 minutes among 13-minute siblings is reading");
});

test("a book with too few timed chapters is left alone", () => {
  // No distribution to judge against: guessing here would delete real reading.
  const stats = book({ 1: 5 * S, 2: 90 * S });
  assert.equal(sanitizeStats(stats).removed.length, 0);
  assert.equal(chapterFence([5 * S, 90 * S]), 0);
});

test("sanitising twice removes nothing the second time", () => {
  const stats = book({ 1: 3 * S, 2: 4 * S, 3: 4 * S, 4: 3 * S, 5: 3 * S, 6: 60 * S });
  assert.ok(sanitizeStats(stats).removed.length > 0);
  assert.equal(sanitizeStats(stats).removed.length, 0);
});

test("one book's fence is never applied to another book", () => {
  const stats = book({ 1: 3 * S, 2: 3 * S, 3: 3 * S, 4: 3 * S, 5: 3 * S, 6: 4 * S });
  stats.chapters.other = Object.fromEntries(
    [1, 2, 3, 4, 5].map((n) => [n, { seconds: 40 * S, visits: 1, lastReadAt: 0 }]),
  );
  stats.books.other = { path: "other", title: "O", seconds: 200 * S, sessions: 1, chapters: 5 };
  sanitizeStats(stats);
  assert.equal(stats.chapters.other["1"].seconds, 40 * S, "long chapters of another book are not noise");
});
