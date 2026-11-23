// How many seconds of the last interval were actually spent reading.
//
// The reader used to credit every interval the tab was *visible*, so a reader
// left open on a desk with nobody touching it accumulated time: a single chapter
// showed 20+ minutes even though nobody had read a line. Two things have to be
// true for time to count:
//
//  * the page is visible (a hidden tab is not being read);
//  * something happened recently — a scroll, a key, a tap — or audio is playing.
//    `IDLE_LIMIT_MS` is generous on purpose: reading a page of a long chapter
//    without touching anything is normal, so the limit is measured from the last
//    real interaction, not from the last flush.
//
// The interval itself is capped: a laptop that slept, a tab that was throttled,
// or a clock jump must not arrive as one huge credit.

/** Hard cap on a single credit, matching the server-side guard. */
export const MAX_SECONDS_PER_TICK = 60;

/**
 * Silence after which the reader is assumed to have walked away.
 *
 * This is also the worst-case over-credit of one walk-away, so it trades two
 * mistakes against each other: too low and a slow reader who is working through
 * one long screen without scrolling loses time; too high and an abandoned tab
 * quietly earns it. 60 s is a screen of text for a slow reader, and a minute of
 * phantom time is the worst a single absence can cost.
 */
export const IDLE_LIMIT_MS = 30_000;

/**
 * Seconds worth crediting for one interval.
 * @param {{ now: number, tick: number, lastActivity: number, playing?: boolean }} state
 * @returns {number} whole seconds, 0 when nothing should be credited
 */
export function creditSeconds({ now, tick, lastActivity, playing = false }) {
  if (!Number.isFinite(now) || !Number.isFinite(tick)) return 0;
  const since = (now - tick) / 1000;
  if (!Number.isFinite(since) || since < 1) return 0; // shorter than a second
  if (!playing) {
    if (!Number.isFinite(lastActivity)) return 0;
    // A sign of life inside the interval means the reader was here for all of it
    // (the interval is 15 s; there is nothing finer to divide it by). Longer
    // silence than the limit credits nothing at all, so the worst a walk-away can
    // cost is one limit's worth of phantom time, and only once.
    if (now - lastActivity > IDLE_LIMIT_MS) return 0;
  }
  return Math.floor(Math.min(since, MAX_SECONDS_PER_TICK));
}
