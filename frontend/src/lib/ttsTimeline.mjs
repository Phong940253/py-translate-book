/**
 * Reading the highlight off a chapter's audio.
 * ... (see the .ts history; this is plain JS so `node --test` can import it)
 */

/**
 * @typedef {object} MetaItem  one paragraph's timing, as `chapter-audio?meta=1`
 *   returns it: `{ i, start, dur, bstart, blen, parts }`.
 * @typedef {object} ChapterAudioMeta  `{ available, exact, total, sr, bytes, items }`.
 */
/**
 * How long the file really is.
 *
 * `audio.duration` is the best answer when it is plausible and a trap when it is
 * not: a media element reports a *guess* for an MP3 (first frame's bitrate times
 * the byte count), it grows while a progressive stream is still downloading, and
 * a bundle is a concatenation of many small MP3s, so the guess can be off by
 * orders of magnitude. Dividing by such a value walked a whole chapter in about
 * three seconds and parked the highlight on the last paragraph while the voice
 * kept reading. The manifest's estimate is never off by more than ~15% on real
 * chapters, so anything outside a generous band around it is discarded.
 */
export function timelineTotal(audioDuration, metaTotal) {
  if (!Number.isFinite(audioDuration) || audioDuration <= 0) return metaTotal;
  if (metaTotal > 0) {
    const ratio = audioDuration / metaTotal;
    if (ratio < 0.6 || ratio > 1.6) return metaTotal;
  }
  return audioDuration;
}

/** Time of `currentTime` on the manifest's own scale (estimate seconds). */
export function secondPosition(
  currentTime,
  { exact, total, duration },
) {
  if (exact) return Math.min(currentTime, total || currentTime);
  const now = duration > 0 ? Math.min(currentTime, duration) : currentTime;
  // `total / meta.total` maps plausible-but-slightly-off element seconds onto
  // manifest seconds. Guarded against a zero estimate.
  const scale = duration > 0 && total > 0 ? duration / total : 1;
  return now / (scale || 1);
}

/** Byte offset of `currentTime` in the virtual file, or `Infinity` without a
 *  usable byte table (so bytes lose every comparison instead of winning it). */
export function bytePosition(currentTime, duration, bytes) {
  if (!(duration > 0)) return Number.POSITIVE_INFINITY;
  return Math.min(1, currentTime / duration) * (bytes || 0);
}

/**
 * Whether the paragraph byte table describes the file being served.
 *
 * Offsets must *increase* with every paragraph (an empty paragraph is dropped
 * server-side). A table where they are all zero still "looks" like a valid table
 * and every position then resolves to the last paragraph — the card jumped
 * straight to the bottom of the chapter. The lengths must also add up to the
 * file size: a table built from an older, longer manifest is worse than none.
 */
export function hasByteTable(meta) {
  if (meta.exact === true) return false; // exact timeline wins, no need to guess
  const items = meta.items;
  if (!items.length) return false;
  if (!items.every((item) => typeof item.bstart === "number" && (item.blen || 0) > 0)) return false;
  if (!((meta.bytes || 0) > 0)) return false;
  const summed = items.reduce((sum, item) => sum + (item.blen || 0), 0);
  if (Math.abs(summed - (meta.bytes || 0)) > 1) return false;
  return items.every((item, index) => index === 0 || (item.bstart || 0) > (items[index - 1].bstart || 0));
}

/** Last item whose boundary is at or before `value` (boundaries increase). */
export function indexAt(items, value, field) {
  let low = 0;
  let high = items.length - 1;
  let found = 0;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (field(items[mid]) <= value) {
      found = mid;
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }
  return found;
}

/** How many paragraphs a single tick is allowed to advance. `timeupdate` fires
 *  a few times a second; anything further is a bad number, not playback. */
export const MAX_JUMP = 3;

/**
 * Which paragraph the voice is on, from two independent answers.
 *
 *   * bytes: a paragraph's audio is exactly its MP3, so its share of the file's
 *     bytes is exact. This is what stopped the card running ahead of the voice
 *     and halting before the end of the chapter.
 *   * seconds: `currentTime` against the timeline, with the element's own
 *     duration trusted only inside a plausible band (see `timelineTotal`).
 *
 * Either can be momentarily wrong (stale manifest row, a duration the browser
 * re-estimates mid-stream). Taking the *earlier* answer means a bad number can
 * only hold the card back briefly, never teleport it. `lastIndex` additionally
 * forbids going backwards and jumping more than `MAX_JUMP` at once.
 */
export function cardIndex({
  items,
  byBytes,
  bytes,
  seconds,
  lastIndex,
}) {
  const byTime = indexAt(items, seconds, (item) => item.start || 0);
  const byByte = byBytes ? indexAt(items, bytes, (item) => item.bstart || 0) : byTime;
  let found = byByte;
  if (byBytes && byByte > byTime + 4) found = byTime;
  if (lastIndex >= 0) {
    if (found > lastIndex + MAX_JUMP) {
      found = Math.abs(byTime - lastIndex) <= MAX_JUMP ? byTime : lastIndex;
    }
    if (found < lastIndex) found = lastIndex;
    if (found > lastIndex + MAX_JUMP) found = lastIndex;
  }
  return found;
}

/**
 * Position inside the found paragraph, 0..1, on the same measure that placed the
 * card (bytes when they are usable, seconds otherwise) — so the sentence
 * highlight cannot disagree with the paragraph highlight about where we are.
 */
export function itemProgress({
  item,
  byBytes,
  bytes,
  seconds,
}) {
  if (byBytes) return Math.max(0, bytes - (item.bstart || 0)) / ((item.blen || 0) || 1);
  return Math.max(0, seconds - item.start) / (item.dur || 1);
}

/**
 * Which sentence of the paragraph is being spoken.
 *
 * Each sentence's share of the paragraph is the share of its sample count, which
 * is how the server split the audio in the first place.
 */
export function partAt(item, progress) {
  const parts = item.parts || [];
  const totalSamples = parts.reduce((sum, part) => sum + (part[2] || 0), 0) || 1;
  let clock = 0;
  for (let index = 0; index < parts.length; index += 1) {
    const share = (parts[index][2] || 0) / totalSamples;
    if (progress < clock + share) return index;
    clock += share;
  }
  return Math.max(0, parts.length - 1);
}

/** Seconds into a paragraph at which sentence `part` begins.
 *
 *  Reading a chapter back to the reader who stopped mid-sentence is a seek, not
 *  a jump to the paragraph: `parts` carries each sentence's share of the item's
 *  audio, so the share before `part` is exactly how far in to start. */
export function partSeconds(item, part) {
  const parts = item?.parts || [];
  const total = parts.reduce((sum, piece) => sum + (piece[2] || 0), 0);
  if (!parts.length || total <= 0) return 0;
  const before = parts.slice(0, Math.max(0, Math.min(part, parts.length)))
    .reduce((sum, piece) => sum + (piece[2] || 0), 0);
  return (before / total) * (Number(item?.dur) || 0);
}

/** The paragraph a play request should start at: the first cached item at or
 *  after `from`, never the chapter's first one. */
export function firstItemAt(items, from) {
  if (!items.length) return null;
  return items.find((item) => item.i >= from) || items[items.length - 1];
}
