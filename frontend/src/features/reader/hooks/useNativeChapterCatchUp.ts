/**
 * Keep the page in step with the screen-off player.
 *
 * `PlaybackService` plays on its own (that is the point: the WebView is frozen),
 * and it can cross one or two chapter boundaries before the reader comes back.
 * On the way back the text on screen is behind the voice — or, worse, the reader
 * would happily start a second playhead. So when the page becomes visible again
 * and the service is further ahead, stop the service and move the reader to the
 * chapter it was reading; that chapter then restarts from its first line (the
 * paragraph inside it is not known to the page).
 */
import { useEffect } from "react";

import { catchUpChapter } from "../audio/chapterNav.mjs";
import { nativeState, nativeStop } from "../audio/nativeAudio";

export function useNativeChapterCatchUp(options: {
  chapterRef: React.RefObject<number | null>;
  totalRef: React.RefObject<number | null>;
  autoPlayRef: React.RefObject<boolean>;
  setChapter: (chapter: number) => void;
}) {
  const { chapterRef, totalRef, autoPlayRef, setChapter } = options;
  useEffect(() => {
    const catchUp = () => {
      if (document.visibilityState !== "visible") return;
      const state = nativeState();
      if (!state?.active) return;
      // The rule (only forward, never past the book) is `chapterNav.mjs`, where
      // the edges are unit tested instead of discovered on a phone.
      const target = catchUpChapter(state.chapter, chapterRef.current, totalRef.current);
      if (target == null) return;
      nativeStop();
      autoPlayRef.current = true;
      setChapter(target);
    };
    document.addEventListener("visibilitychange", catchUp);
    return () => document.removeEventListener("visibilitychange", catchUp);
  }, [autoPlayRef, chapterRef, setChapter, totalRef]);
}
