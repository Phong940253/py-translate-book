// The rules that place the highlight on a paragraph, as numbers.
//
// Each case here used to be learned from a user report ("the highlight jumps to
// the bottom of the chapter", "the card runs ahead of the voice") and was only
// guarded by reader-chapter-pacing.e2e.mjs — a 20-second browser test that
// flakes under load. These run in milliseconds and say the same thing.
import test from "node:test";
import assert from "node:assert/strict";

const tl = await import("../src/lib/ttsTimeline.mjs");

/** A manifest of `n` paragraphs, 3 s each, 48 kB each. */
function meta(n = 10, options = {}) {
  const items = [];
  let bytes = 0;
  for (let index = 0; index < n; index += 1) {
    items.push({
      i: index + 1,
      start: index * 3,
      dur: 3,
      bstart: bytes,
      blen: 48000,
      parts: [[0, 10, 3 * 8000]],
    });
    bytes += 48000;
  }
  return { available: true, total: n * 3, sr: 8000, bytes, items, ...options };
}

test("a duration outside the plausible band is ignored, not trusted", () => {
  // 0.4 s for a 9-minute chapter made the card sweep the whole chapter in three
  // seconds and park on the last paragraph while the voice kept reading.
  assert.equal(tl.timelineTotal(0.4, 540), 540);
  // The other direction: a stream still downloading reports a growing duration.
  assert.equal(tl.timelineTotal(1800, 540), 540);
  assert.equal(tl.timelineTotal(Number.NaN, 540), 540);
  assert.equal(tl.timelineTotal(0, 540), 540);
  // Inside the band the element knows better than the sample estimate (~6% off).
  assert.equal(tl.timelineTotal(499.4, 494.4), 499.4);
});

test("an exact timeline is compared directly, with no estimate and no clamp", () => {
  const exact = { exact: true, total: 30, duration: 30 };
  assert.equal(tl.secondPosition(12, exact), 12);
  assert.equal(tl.secondPosition(45, exact), 30); // past the end clamps to total
  // Without `exact` the element's seconds are mapped onto the manifest scale.
  const estimate = { exact: false, total: 30, duration: 40 };
  assert.equal(tl.secondPosition(20, estimate), 15);
});

test("a byte table must add up to the file and must increase", () => {
  assert.equal(tl.hasByteTable(meta()), true);
  // Offsets all zero: every position resolves to the last paragraph.
  const flat = meta();
  flat.items = flat.items.map((item) => ({ ...item, bstart: 0 }));
  assert.equal(tl.hasByteTable(flat), false);
  // Lengths from an older, longer manifest: the table describes another file.
  const stale = meta();
  stale.bytes = 999;
  assert.equal(tl.hasByteTable(stale), false);
  // A paragraph without audio cannot contribute a range.
  const holey = meta();
  holey.items[3].blen = 0;
  assert.equal(tl.hasByteTable(holey), false);
  // `exact` means the timeline is authoritative; bytes are not needed.
  assert.equal(tl.hasByteTable(meta(10, { exact: true })), false);
});

test("bytes place the card, the timeline holds it back when they disagree", () => {
  const items = meta().items;
  // Byte position says paragraph 5 (index 4), timeline says 2: bytes win.
  const near = tl.cardIndex({ items, byBytes: true, bytes: 4 * 48000 + 1, seconds: 6, lastIndex: 3 });
  assert.equal(near, 4);
  // Bytes race far ahead of the timeline (>4 paragraphs): the timeline answers.
  const racing = tl.cardIndex({ items, byBytes: true, bytes: 9 * 48000 + 1, seconds: 6, lastIndex: 2 });
  assert.equal(racing, 2);
});

test("one tick cannot teleport the card, and time never runs backwards", () => {
  const items = meta().items;
  // A bad number pointing at the last paragraph while the card is at 1.
  const jumped = tl.cardIndex({ items, byBytes: true, bytes: 9 * 48000, seconds: 9, lastIndex: 1 });
  assert.ok(jumped <= 4, `advanced ${jumped - 1} paragraphs in one tick`);
  // A rewind is ignored: the source is one continuous file.
  const back = tl.cardIndex({ items, byBytes: true, bytes: 0, seconds: 0, lastIndex: 6 });
  assert.equal(back, 6);
});

test("the sentence highlight shares the card's measure", () => {
  const item = meta().items[0];
  assert.equal(tl.itemProgress({ item, byBytes: true, bytes: 24000, seconds: 99 }), 0.5);
  assert.equal(tl.itemProgress({ item, byBytes: false, bytes: 0, seconds: 1.5 }), 0.5);
  // A paragraph split into three sentences of equal samples.
  const split = { ...item, parts: [[0, 4, 8000], [5, 9, 8000], [10, 14, 8000]] };
  assert.equal(tl.partAt(split, 0.1), 0);
  assert.equal(tl.partAt(split, 0.5), 1);
  assert.equal(tl.partAt(split, 0.99), 2);
});

test("a play request starts at the asked paragraph, or the nearest after it", () => {
  const items = meta().items;
  assert.equal(tl.firstItemAt(items, 4).i, 4);
  // The bundle stops short of the paragraph: never fall back to the first one.
  assert.equal(tl.firstItemAt(items, 99).i, items[items.length - 1].i);
  assert.equal(tl.firstItemAt([], 3), null);
});

test("indexAt finds the last boundary at or before the position", () => {
  const items = meta().items;
  assert.equal(tl.indexAt(items, 0, (item) => item.start), 0);
  assert.equal(tl.indexAt(items, 7.5, (item) => item.start), 2);
  assert.equal(tl.indexAt(items, 1e9, (item) => item.start), items.length - 1);
});

test("resuming mid-paragraph seeks by the sentence's share of the audio", () => {
  // Three sentences in one paragraph, 2 s + 1 s + 5 s of audio.
  const item = { i: 4, start: 30, dur: 8, bstart: 0, blen: 8000, parts: [[0, 5, 16000], [5, 8, 8000], [8, 20, 40000]] };
  assert.equal(tl.partSeconds(item, 0), 0);
  assert.equal(tl.partSeconds(item, 1), 2);
  assert.equal(tl.partSeconds(item, 2), 3);
  // A part past the end is the end, not a crash, and an item without parts has
  // nothing to skip.
  assert.equal(tl.partSeconds(item, 9), 8);
  assert.equal(tl.partSeconds({ i: 1, start: 0, dur: 4, parts: [] }, 2), 0);
  assert.equal(tl.partSeconds(null, 1), 0);
  assert.equal(tl.partSeconds({ dur: 4, parts: [[0, 1, 0]] }, 1), 0);
});
