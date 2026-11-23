import assert from "node:assert/strict";
import test from "node:test";

import { IDLE_LIMIT_MS, MAX_SECONDS_PER_TICK, creditSeconds } from "../src/lib/readingTime.mjs";
import { MAX_SECONDS_PER_TICK as STORED_CAP } from "../src/lib/readingStatsCore.mjs";

const S = 1000;

test("a reader who scrolled a moment ago earns the whole interval", () => {
  // Steady state: one scroll, then read. Every 15 s flush credits 15 s.
  let credited = 0;
  for (let i = 1; i <= 4; i++) {
    const now = i * 15 * S;
    // A scroll a few seconds before each flush: steady-state reading.
    credited += creditSeconds({ now, tick: (i - 1) * 15 * S, lastActivity: now - 5 * S });
  }
  assert.equal(credited, 60);
});

test("an idle but visible tab credits nothing", () => {
  // The reported bug: a chapter showed 20+ minutes because the tab stayed
  // visible on a desk. Every 15 s interval used to be credited.
  const now = 20 * 60 * S;
  const lastActivity = 21 * 60 * S;      // walked away 20 min ago... in the past
  assert.equal(
    creditSeconds({ now, tick: now - 15 * S, lastActivity: now - 20 * 60 * S }),
    0,
    "twenty minutes of nobody here must not become twenty minutes of reading",
  );
  assert.equal(creditSeconds({ now, tick: now - 15 * S, lastActivity: now - 21 * 60 * S }), 0);
});

test("silence just under the limit still counts, because a page takes time", () => {
  // A slow reader working through one screen: 20 s since the last scroll.
  const now = 90 * S;
  assert.equal(creditSeconds({ now, tick: now - 15 * S, lastActivity: 70 * S }), 15);
});

test("one walk-away can cost at most a minute of phantom time", () => {
  const away = IDLE_LIMIT_MS + 1;
  const now = 60 * 60 * S;
  assert.equal(creditSeconds({ now, tick: now - away, lastActivity: now - away }), 0);
  // The interval that straddles the limit still counts, capped by the interval
  // itself: the silence beyond the limit never arrives as reading time.
  assert.equal(creditSeconds({ now, tick: now - 15 * S, lastActivity: now - IDLE_LIMIT_MS }), 15);
});

test("a key press inside the interval covers the whole interval", () => {
  // 15 s interval, key pressed 5 s before the flush: the reader was reading.
  const now = 75 * S;
  assert.equal(creditSeconds({ now, tick: 60 * S, lastActivity: 70 * S }), 15);
});

test("a sub-second interval is not credited", () => {
  assert.equal(creditSeconds({ now: 500, tick: 0, lastActivity: 500 }), 0);
});

test("a clock jump or a slept laptop cannot arrive as one huge credit", () => {
  // A tab that was throttled for 200 s while the reader kept touching it: the
  // credit stops at the last sign of life, not at 200 s of reading.
  const now = 9 * 60 * 60 * S;
  assert.equal(
    creditSeconds({ now, tick: now - 200 * S, lastActivity: now - 10 * S }),
    MAX_SECONDS_PER_TICK,
  );
  // Audio keeps playing through a throttle, so the same cap applies there.
  assert.equal(
    creditSeconds({ now, tick: now - 200 * S, lastActivity: now - 10 * S, playing: true }),
    MAX_SECONDS_PER_TICK,
  );
});

test("audio playing counts as reading even without any interaction", () => {
  const now = 20 * 60 * S;
  assert.equal(
    creditSeconds({ now, tick: now - 15 * S, lastActivity: now - 20 * 60 * S, playing: true }),
    15,
  );
});

test("junk timestamps credit nothing", () => {
  assert.equal(creditSeconds({ now: NaN, tick: 0, lastActivity: 0 }), 0);
  assert.equal(creditSeconds({ now: 10 * S, tick: NaN, lastActivity: 0 }), 0);
  assert.equal(creditSeconds({ now: 10 * S, tick: 0, lastActivity: NaN }), 0);
  assert.ok(IDLE_LIMIT_MS > 0);
});

test("the client cap matches the cap the stored stats enforce", () => {
  // Two copies of one number: the hook must never hand the store more than the
  // store will keep, or the flush and the ledger would disagree about the day.
  assert.equal(MAX_SECONDS_PER_TICK, STORED_CAP);
});
