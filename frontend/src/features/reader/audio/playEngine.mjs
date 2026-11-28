/* Which engine plays a chapter, and what has to be silenced first.
 *
 * Two players exist: the page's `<audio>` (sentence stream, offline packs from
 * the Cache API) and the Android service `PytbAudio` (one continuous chapter,
 * survives the screen going off). Two rules keep them from talking at once —
 * the failure mode a user hears as "two people reading":
 *
 *  1. a `blob:` URL can only be played by the page (MediaPlayer cannot open it);
 *  2. whichever engine is *not* chosen has to be stopped, not just ignored.
 *
 * Kept as plain data so the rule can be unit tested in milliseconds instead of
 * through a browser or a phone.
 */

/** @returns {{ engine: "native" | "element", stopElement: boolean, stopNative: boolean }} */
export function planPlayback({ hasNative, src }) {
  const playableNatively = hasNative
    && (src === undefined || src === null || /^https?:/i.test(String(src)));
  return {
    engine: playableNatively ? "native" : "element",
    // Always: a previous session may still be running on the other path.
    stopElement: true,
    stopNative: !playableNatively,
  };
}
