// What the reading position means, apart from React: what to do with a saved one
// when the book opens, and what to write while (or before) a chapter is on
// screen. Pure, so node:test can cover both without a browser.

/** Turn a saved `pos` into what opening its chapter should do.
 *
 *  The voice starts by itself only when the reader was listening when they left;
 *  somebody who was reading in silence gets their paragraph back in silence.
 *  States written before the flag existed say nothing about it, so: silent. */
export function restorePlan(pos) {
  const ch = Number(pos?.ch) || null;
  if (ch == null) return null;
  const item = pos.item == null || !Number.isFinite(Number(pos.item)) ? null : Number(pos.item);
  const sc = pos.sc == null ? NaN : Number(pos.sc);
  return {
    ch,
    item,
    part: Number(pos.part) || 0,
    speak: item != null && pos.listening === true,
    sc: Number.isFinite(sc) ? sc : null,
  };
}

/** The `pos` to save.
 *
 *  `settled` is false until the chapter's document is on screen. Until then the
 *  scroll position is not the reader's, it is an empty frame's: writing it
 *  replaced the saved place with "top of the chapter", so closing the page
 *  before the text arrived lost the place it had opened to restore. */
export function positionToSave({
  known, chapter, total, sc, settled, spokenItem, spokenPart, listening, itemInView,
}) {
  const same = Number(known?.ch) === chapter;
  const pos = { ...(known ?? {}), v: 2, ch: chapter };
  pos.pct = total ? Math.max(1, Math.min(100, Math.round((chapter * 100) / total))) : undefined;
  if (!settled && spokenItem == null) {
    if (same) return pos;
    pos.sc = 0;
    delete pos.item;
    delete pos.part;
    delete pos.listening;
    return pos;
  }
  pos.sc = Math.round((Number(sc) || 0) * 1000) / 1000;
  const item = spokenItem ?? itemInView;
  if (item != null && item >= 0) pos.item = item;
  else delete pos.item;
  if (spokenItem != null && spokenPart > 0) pos.part = spokenPart;
  else delete pos.part;
  if (listening && spokenItem != null) pos.listening = true;
  else delete pos.listening;
  return pos;
}
