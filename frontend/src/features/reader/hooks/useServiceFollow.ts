/**
 * Wiring between the reading service and the page's chapter state.
 *
 * The service reads on by itself (its queue is what keeps reading alive with
 * the screen off), so the page has to *follow* it: show the chapter it moved
 * to, and remember the position the voice is at so the reader can adopt the
 * session there instead of restarting the chapter from its first line.
 *
 * All the judgement lives in `audio/followService.mjs`; this hook only keeps
 * the reference and hands it to the reader when the new chapter is loaded.
 */
import { useCallback, useRef } from "react";

import { useNativeChapterCatchUp } from "./useNativeChapterCatchUp";

export function useServiceFollow(options: {
  chapterRef: React.RefObject<number | null>;
  totalRef: React.RefObject<number | null>;
  autoPlayRef: React.RefObject<boolean>;
  setChapter: (chapter: number) => void;
}) {
  const { chapterRef, totalRef, autoPlayRef, setChapter } = options;
  const followRef = useRef<{ chapter: number; position: number } | null>(null);

  const onAdvance = useCallback((next: number, position: number) => {
    followRef.current = { chapter: next, position };
    // Keep the session: the voice is already there and the reader only has to
    // put the right text underneath it.
    autoPlayRef.current = true;
    setChapter(next);
  }, [autoPlayRef, setChapter]);

  useNativeChapterCatchUp({ chapterRef, totalRef, onAdvance });

  /** The position to adopt if the reader was following, else `null`. */
  const takeFollow = useCallback((chapter: number | null) => {
    const pending = followRef.current;
    followRef.current = null;
    if (!pending || chapter == null || pending.chapter !== chapter) return null;
    return pending.position;
  }, []);

  return { takeFollow };
}
