/* next / previous at every edge, in milliseconds.
 *
 * These are the cases that showed up as "it jumped to a blank chapter" or "next
 * did nothing" — cheap to state, expensive to find through the UI.
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { catchUpChapter, stepChapter } from "../src/features/reader/audio/chapterNav.mjs";

test("next moves one chapter forward", () => {
  assert.equal(stepChapter(5, 10, 1), 6);
});

test("previous moves one chapter back", () => {
  assert.equal(stepChapter(5, 10, -1), 4);
});

test("previous on the first chapter stays put", () => {
  assert.equal(stepChapter(1, 10, -1), null);
});

test("next on the last chapter stays put", () => {
  assert.equal(stepChapter(10, 10, 1), null);
});

test("a book with one chapter cannot move at all", () => {
  assert.equal(stepChapter(1, 1, 1), null);
  assert.equal(stepChapter(1, 1, -1), null);
});

test("without a chapter count nothing moves (still loading)", () => {
  assert.equal(stepChapter(3, undefined, 1), null);
  assert.equal(stepChapter(3, null, 1), null);
  assert.equal(stepChapter(undefined, 10, 1), null);
});

test("a garbage chapter number does not open chapter 0", () => {
  assert.equal(stepChapter(0, 10, -1), null);
  assert.equal(stepChapter(Number.NaN, 10, 1), null);
});

test("the catch-up only moves forward, never back", () => {
  assert.equal(catchUpChapter(7, 5, 20), 7, "service is ahead: follow it");
  assert.equal(catchUpChapter(5, 5, 20), null, "same chapter: nothing to do");
  assert.equal(catchUpChapter(4, 5, 20), null, "service behind: leave the reader alone");
});

test("the catch-up ignores a chapter past the end of the book", () => {
  assert.equal(catchUpChapter(21, 5, 20), null);
});

test("the catch-up ignores nonsense from the service", () => {
  assert.equal(catchUpChapter(0, 5, 20), null);
  assert.equal(catchUpChapter(undefined, 5, 20), null);
  assert.equal(catchUpChapter(7, 0, 20), null);
});
