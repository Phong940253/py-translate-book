import assert from "node:assert/strict";
import test from "node:test";

import { IDLE_LIMIT_MS, MAX_SECONDS_PER_TICK, creditSeconds } from "../src/lib/readingTime.mjs";
import { MAX_SECONDS_PER_TICK as STORED_CAP } from "../src/lib/readingStatsCore.mjs";

const S = 1000;

test("a reader who scrolled a moment ago earns the whole interval", () => {
  // Steady state: one scroll, then read. Every 15 s flush credits 15 s.
  const start = 0;
  let credited = 0;
  for (let i = 1; i <= 4; i++) {
    credited += creditSeconds({ now: i * 15 * S, tick: start + (i - 1) * 15 * S, lastActivity: start });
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
  // A slow reader working through one screen: 50 s since the last scroll.
  const now = 90 * S;
  assert.equal(creditSeconds({ now, tick: now - 15 * S, lastActivity: 40 * S }), 15);
});

test("one walk-away can cost at most a minute of phantom time", () => {
  const away = IDLE_LIMIT_MS + 1;
  const now = 60 * 60 * S;
  assert.equal(creditSeconds({ now, tick: now - away, lastActivity: now - away }), 0);
  // …and the interval that straddles the limit is capped by the time since the
  // last sign of life, never by the whole gap.
  assert.equal(
    creditSeconds({ now, tick: now - 5 * 60 * S, lastActivity: now - 30 * S }),
    30,
  );
});

test("the interval is never credited past the last sign of life", () => {
  // Idle for 60 s, then a key press: only the seconds since that press count.
  const now = 75 * S;
  assert.equal(creditSeconds({ now, tick: 15 * S, lastActivity: 70 * S }), 5);
});

test("a sub-second interval is not credited", () => {
  assert.equal(creditSeconds({ now: 500, tick: 0, lastActivity: 500 }), 0);
});

test("a clock jump or a slept laptop cannot arrive as one huge credit", () => {
  // A tab that was throttled for 200 s while the reader kept touching it: one
  // interval of 200 s must arrive as the cap, not as 200 s of reading.
  const now = 9 * 60 * 60 * S;
  assert.equal(
    creditSeconds({ now, tick: now - 200 * S, lastActivity: now - IDLE_LIMIT_MS }),
    MAX_SECONDS_PER_TICK,
  );
  // …and it cannot be credited twice for the same interval either.
  assert.equal(
    creditSeconds({ now, tick: now - 200 * S, lastActivity: now - IDLE_LIMIT_MS, playing: true }),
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
  assert.ok(IDLE_LIMIT_MS >= MAX_SECONDS_PER_TICK);
});

test("the client cap matches the cap the stored stats enforce", () => {
  // Two copies of one number: the hook must never hand the store more than the
  // store will keep, or the flush and the ledger would disagree about the day.
  assert.equal(MAX_SECONDS_PER_TICK, STORED_CAP);
});
