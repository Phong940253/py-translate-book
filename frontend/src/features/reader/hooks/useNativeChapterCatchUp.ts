/**
 * Keep the page in step with the screen-off player.
 *
 * `PlaybackService` reads on its own (that is the point: the WebView is frozen
 * while the screen is off) and it carries a queue of the next chapters, so it
 * can cross a chapter boundary with nobody watching. When it does, the text,
 * the paragraph card and the sentence highlight stay on the chapter the user
 * started while the voice has already moved on — the mismatch looks like a
 * broken highlight but it is really two different chapters on screen and in the
 * ear.
 *
 * So: while the page is visible and the service is playing, look at where the
 * service is, and hand the caller the chapter to show. The decision itself is
 * `audio/followService.mjs` (unit tested); this hook only does the timing.
 *
 * Nothing here stops the service: the caller adopts the session at the paragraph
 * the voice is on, so following costs a paragraph restart instead of silence.
 */
import { useEffect } from "react";

import { followTarget } from "../audio/followService.mjs";
import { nativeState } from "../audio/nativeAudio";

/** Fast enough that the card is never pinned to the wrong chapter for long. */
export const FOLLOW_POLL_MS = 1000;

export function useNativeChapterCatchUp(options: {
  chapterRef: React.RefObject<number | null>;
  totalRef: React.RefObject<number | null>;
  onAdvance: (chapter: number, position: number) => void;
  /** Off while the reader already knows why the chapter changes. */
  enabled?: boolean;
}) {
  const { chapterRef, totalRef, onAdvance, enabled = true } = options;

  useEffect(() => {
    if (!enabled) return;
    const tick = () => {
      if (document.visibilityState !== "visible") return;
      const state = nativeState();
      if (!state) return;
      const target = followTarget(state, chapterRef.current, totalRef.current);
      if (target == null) return;
      onAdvance(target, Number(state.position) || 0);
    };
    tick();
    const timer = window.setInterval(tick, FOLLOW_POLL_MS);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [chapterRef, enabled, onAdvance, totalRef]);
}
