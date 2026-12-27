// The reading position: where the reader is, what is saved, what is restored.
import test from "node:test";
import assert from "node:assert/strict";
import { installBrowser, load } from "./helpers/browser.mjs";

installBrowser();
const { itemAtScroll, applyScrollRatio } = await load("features/reader/hooks/useReaderScroll.ts");
const { restorePlan, positionToSave } = await load("features/reader/hooks/readingPosition.mjs");
const { bookEtaSeconds } = await load("lib/readerProgress.mjs");

/** `rects` are where the paragraphs sit relative to the viewport. */
function page(rects, box = null) {
  const view = { getBoundingClientRect: () => ({ top: -900, left: 0 }), scrollWidth: 400, clientWidth: 400 };
  return {
    doc: { scrollingElement: view, querySelector: () => box },
    blocks: { byItem: new Map(rects.map((rect, i) => [i, { getBoundingClientRect: () => rect }])) },
  };
}

test("the paragraph at the top follows the scroll (H24)", () => {
  const { doc, blocks } = page([
    { top: -900, bottom: -600 }, { top: -580, bottom: -200 }, { top: -180, bottom: 90 }, { top: 110, bottom: 400 },
  ]);
  assert.equal(itemAtScroll(doc, blocks), 2);
});

test("paged mode measures and moves the column box (M35)", () => {
  const behaviours = [];
  const box = {
    getBoundingClientRect: () => ({ top: 0, left: 0 }),
    scrollWidth: 4400, clientWidth: 400, style: { scrollBehavior: "smooth" },
    set scrollLeft(value) { this.left = value; behaviours.push(this.style.scrollBehavior); },
  };
  const { doc, blocks } = page([
    { left: -800, right: -440 }, { left: -400, right: -40 }, { left: 0, right: 360 }, { left: 440, right: 800 },
  ], box);
  assert.equal(itemAtScroll(doc, blocks, "page"), 2);
  assert.equal(applyScrollRatio({ contentDocument: doc }, "page", 0.5), true);
  assert.equal(box.left, 2000);
  assert.deepEqual(behaviours, ["auto"], "a restore must not animate");
  assert.equal(box.style.scrollBehavior, "smooth");
});

test("the voice resumes only for a reader who was listening (M32)", () => {
  assert.equal(restorePlan({ ch: 3, item: 12, part: 2, sc: 0.4 }).speak, false);
  assert.deepEqual(restorePlan({ ch: 3, item: 12, part: 2, sc: 0.4, listening: true }),
    { ch: 3, item: 12, part: 2, speak: true, sc: 0.4 });
  assert.equal(restorePlan({ ch: 3, listening: true }).speak, false);
  assert.equal(restorePlan({}), null);
});

const save = (over) => positionToSave({
  known: {}, chapter: 3, total: 10, sc: 0, settled: true,
  spokenItem: null, spokenPart: 0, listening: false, itemInView: 0, ...over,
});

test("a save before the text is on screen keeps the saved place (M37)", () => {
  const known = { v: 2, ch: 3, sc: 0.62, item: 40, listening: true };
  const kept = save({ known, settled: false });
  assert.equal(kept.sc, 0.62);
  assert.equal(kept.item, 40);
  assert.equal(kept.listening, true);
  // Another chapter: the old share says nothing about it.
  const moved = save({ known, chapter: 4, settled: false });
  assert.deepEqual([moved.ch, moved.sc, moved.item, moved.listening], [4, 0, undefined, undefined]);
});

test("listening is recorded while the voice runs and cleared after", () => {
  const live = save({ spokenItem: 5, spokenPart: 2, listening: true, sc: 0.3 });
  assert.deepEqual([live.item, live.part, live.listening], [5, 2, true]);
  const silent = save({ known: live, itemInView: 7, sc: 0.35 });
  assert.deepEqual([silent.item, silent.part, silent.listening], [7, undefined, undefined]);
});

test("the book ETA uses the reader's measured speed", () => {
  const stats = { chapters: { b: { 1: { seconds: 600, visits: 1 } } } };
  const eta = (chapterChars) => bookEtaSeconds({
    ch: 1, total: 100, chars: 2_000_000, chapterChars, stats, path: "b", chapter: 1,
  });
  // 20 000 characters in 10 minutes: 2 000 a minute, twice the default.
  assert.equal(eta(20_000), 60_000);
  assert.equal(eta(undefined), 120_000);
});
