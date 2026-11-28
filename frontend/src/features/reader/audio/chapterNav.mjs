/* Where "next chapter" / "previous chapter" may go.
 *
 * The lock-screen buttons, the panel arrows and the end of a chapter all ask the
 * same question, and the answer has to hold at the edges: on chapter 1 "previous"
 * must not go to 0, on the last chapter "next" must not go past the book, and a
 * book whose chapter count is not known yet must not move at all. Those edges are
 * where the reader used to jump to a blank chapter or re-open the current one, so
 * the rule lives here where it can be tested in a millisecond.
 */

/**
 * @param {number|undefined|null} chapter  current chapter, 1-based
 * @param {number|undefined|null} total    chapter count of the book
 * @param {number} delta                   +1 or -1
 * @returns {number|null} the chapter to open, or null for "stay put"
 */
export function stepChapter(chapter, total, delta) {
  const current = Number(chapter);
  const count = Number(total);
  if (!Number.isFinite(current) || current < 1) return null;
  if (!Number.isFinite(count) || count < 1) return null;
  const target = current + (delta < 0 ? -1 : 1);
  if (target < 1 || target > count) return null;
  return target;
}

/** The chapter a screen-off session ended on, if the reader should follow it. */
export function catchUpChapter(played, chapter, total) {
  const playedNow = Number(played);
  const current = Number(chapter);
  const count = Number(total);
  if (!Number.isFinite(playedNow) || playedNow < 1) return null;
  if (!Number.isFinite(current) || current < 1) return null;
  if (playedNow <= current) return null;
  if (Number.isFinite(count) && count > 0 && playedNow > count) return null;
  return playedNow;
}
