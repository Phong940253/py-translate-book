/**
 * Should the reader move to another chapter because the voice already did?
 *
 * In the app the reading session belongs to a foreground service, and that
 * service carries a queue of the next chapters (it is the only way to keep
 * reading with the screen off). When the queue advances, the page is still on
 * the chapter the user started: the audio reads chapter N+1 while the text, the
 * paragraph card and the sentence highlight stay on chapter N — which looks
 * exactly like "the highlight is broken", except the voice is ahead of the book.
 *
 * The decision is a pure function so the edges (a service reporting chapter 0
 * after it stopped, a book of unknown length, a number from another book) are
 * unit tested instead of discovered on a phone.
 */

/**
 * The service queues two chapters ahead, so a jump of two is a real follow. A
 * bigger one is another book (or garbage) — the page must not jump there.
 */
export const MAX_FOLLOW_JUMP = 2;

/**
 * The chapter the reader should follow to, or `null` when it is already there.
 *
 * @param {{active?: boolean, playing?: boolean, chapter?: number}|null} state
 * @param {number|null} pageChapter
 * @param {number|null} total
 * @returns {number|null}
 */
export function followTarget(state, pageChapter, total) {
  if (!state || !state.active || !state.playing) return null;
  // Strictly numbers: the bridge answers JSON, so a string here is a bug on the
  // other side, not something to coerce into a chapter jump.
  const played = state.chapter;
  const shown = pageChapter;
  if (typeof played !== "number" || !Number.isInteger(played) || played < 1) return null;
  if (typeof shown !== "number" || !Number.isInteger(shown) || shown < 1) return null;
  if (played === shown) return null;
  const span = Number(total);
  if (Number.isInteger(span) && span > 0 && played > span) return null;
  if (Math.abs(played - shown) > MAX_FOLLOW_JUMP) return null;
  return played;
}

/**
 * Where the voice is, in seconds, inside the chapter it is reading.
 *
 * Guarded on both ends: `position` runs ahead of `duration` while a file is
 * still being probed, and a negative or NaN value must not move the card.
 *
 * @param {{position?: number, duration?: number}|null} state
 * @returns {number}
 */
export function serviceSeconds(state) {
  const position = Number(state?.position) || 0;
  const duration = Number(state?.duration) || 0;
  if (!(position > 0)) return 0;
  if (duration > 0 && position > duration) return duration;
  return position;
}

/**
 * Which document item the voice is on, from the chapter's own timeline.
 *
 * `items` is the bundle manifest (`{i, start, dur}` per rendered paragraph, in
 * audio seconds). A chapter whose manifest is missing or empty has no answer —
 * the caller then starts at the top rather than guessing.
 *
 * @param {Array<{i: number, start: number, dur: number}>|undefined} items
 * @param {number} seconds
 * @returns {number}
 */
export function adoptIndex(items, seconds) {
  if (!Array.isArray(items) || !items.length) return 0;
  const at = Math.max(0, Number(seconds) || 0);
  let best = Number(items[0]?.i);
  for (const item of items) {
    if (!item || !Number.isInteger(Number(item.i))) continue;
    if ((Number(item.start) || 0) <= at + 0.001) best = Number(item.i);
    else break;
  }
  return Number.isInteger(best) && best >= 0 ? best : 0;
}

/** How many chapters the service keeps queued while it reads. */
export const QUEUE_DEPTH = 2;

/**
 * The chapters to hand a running session after the page adopted it.
 *
 * The queue given at `play()` only covers a screen-off crossing; without a
 * refill the service runs out and stops by itself ("read-aloud stopped after a
 * few chapters"). The page refills whenever it follows the voice, so a reader
 * with the screen on can listen for as long as the book lasts.
 *
 * @param {number} chapter the chapter being read
 * @param {number|null} total
 * @param {number} [depth]
 * @returns {number[]}
 */
export function queueAfter(chapter, total, depth = QUEUE_DEPTH) {
  const from = chapter;
  if (typeof from !== "number" || !Number.isInteger(from) || from < 1) return [];
  const span = Number(total);
  const stop = Number.isInteger(span) && span > 0 ? span : from + depth;
  const out = [];
  for (let step = 1; step <= depth; step += 1) {
    const next = from + step;
    if (next <= stop) out.push(next);
  }
  return out;
}
