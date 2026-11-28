/**
 * The reader must show the chapter the voice is reading.
 *
 * In the app the session belongs to `PlaybackService`, which carries a queue of
 * the next chapters so reading survives a frozen WebView. When it advances, the
 * page used to stay on the chapter the user started: audio on chapter 675, text
 * and highlight on 674 — reported as "highlight stuck on the old chapter".
 *
 * `followTarget` decides when to follow (unit tested here, so the phone is only
 * needed for the wiring), `serviceSeconds` guards the position the card adopts,
 * and `adoptIndex` maps that position to a paragraph of the new chapter.
 */
import assert from "node:assert/strict";
import test from "node:test";

import { adoptIndex, followTarget, serviceSeconds } from "../src/features/reader/audio/followService.mjs";

const playing = (chapter, extra = {}) => ({
  active: true, playing: true, chapter, position: 0, duration: 0, ...extra,
});

test("the next chapter the service moved to is followed", () => {
  assert.equal(followTarget(playing(675), 674, 800), 675);
  assert.equal(followTarget(playing(673), 674, 800), 673);
});

test("the chapter already on screen is not followed", () => {
  assert.equal(followTarget(playing(674), 674, 800), null);
});

test("a stopped or paused service never moves the page", () => {
  assert.equal(followTarget({ ...playing(675), active: false }, 674, 800), null);
  assert.equal(followTarget({ ...playing(675), playing: false }, 674, 800), null);
  assert.equal(followTarget(null, 674, 800), null);
});

test("a number from nowhere is refused", () => {
  // A destroyed service answers chapter 0; another book's index is not a
  // chapter either.
  assert.equal(followTarget(playing(0), 674, 800), null);
  assert.equal(followTarget(playing(-3), 674, 800), null);
  assert.equal(followTarget(playing(Number.NaN), 674, 800), null);
  assert.equal(followTarget(playing("675"), 674, 800), null);
  assert.equal(followTarget(playing(1.5), 674, 800), null);
  // Past the end of the book.
  assert.equal(followTarget(playing(801), 674, 800), null);
});

test("a jump of several chapters is not a follow", () => {
  // The service only ever crosses one boundary at a time; a bigger number means
  // the two sides are talking about different books.
  assert.equal(followTarget(playing(680), 674, 800), null);
  assert.equal(followTarget(playing(677), 674, 800), null);
  // The queue holds two chapters, so two ahead is a real follow.
  assert.equal(followTarget(playing(676), 674, 800), 676);
});

test("an unknown book length does not block following", () => {
  assert.equal(followTarget(playing(675), 674, null), 675);
  assert.equal(followTarget(playing(675), 674, 0), 675);
});

test("the adopted position is the one the voice is at", () => {
  assert.equal(serviceSeconds({ position: 125.5, duration: 900 }), 125.5);
  assert.equal(serviceSeconds({ position: 0, duration: 900 }), 0);
  // `position` runs past `duration` while a file is still being probed.
  assert.equal(serviceSeconds({ position: 950, duration: 900 }), 900);
  assert.equal(serviceSeconds({ position: Number.NaN, duration: 900 }), 0);
  assert.equal(serviceSeconds({ position: -4, duration: 900 }), 0);
  assert.equal(serviceSeconds(null), 0);
});

test("the position lands on the paragraph that is playing", () => {
  const items = [
    { i: 0, start: 0, dur: 10 },
    { i: 3, start: 10, dur: 12 },
    { i: 7, start: 22, dur: 8 },
  ];
  assert.equal(adoptIndex(items, 0), 0);
  assert.equal(adoptIndex(items, 9.9), 0);
  assert.equal(adoptIndex(items, 10.2), 3);
  assert.equal(adoptIndex(items, 30), 7);
  // The card must never jump to the first paragraph when the voice is deep in
  // the chapter: past the last start, the last paragraph wins.
  assert.equal(adoptIndex(items, 1000), 7);
});

test("a chapter with no manifest starts at the top instead of guessing", () => {
  assert.equal(adoptIndex(undefined, 42), 0);
  assert.equal(adoptIndex([], 42), 0);
  assert.equal(adoptIndex([{ i: Number.NaN, start: 0, dur: 1 }], 5), 0);
});
