/**
 * Take over a session the reading service already moved on from.
 *
 * `PlaybackService` carries a queue of the next chapters so reading survives a
 * frozen WebView, which means it can cross into the next chapter while the page
 * is watching. Showing that chapter is half the job; the voice is already a few
 * paragraphs in, so the page looks the paragraph up in the chapter's own bundle
 * timeline (`adoptIndex`) and continues from there instead of restarting the
 * chapter — and instead of leaving the card on the previous chapter while the
 * voice reads a different one.
 */
import { useCallback } from "react";

import { adoptIndex } from "./followService.mjs";
import { ensureChapterSource } from "./chapterSource";
import { nativeStop } from "./nativeAudio";

export function useServiceAdopt(options: {
  chapter: number | null;
  path: string;
  voiceRef: React.RefObject<string>;
  /** `useChapterBundle`'s loader: chapter, voice, from → the bundle's metadata. */
  loadBundle: (chapter: number, voice: string, from?: number) => Promise<unknown>;
  forgetBundle: () => void;
  setNotice: (text: string) => void;
  playFrom: (index: number) => Promise<void>;
}) {
  const { chapter, path, voiceRef, loadBundle, forgetBundle, setNotice, playFrom } = options;
  return useCallback(async (position: number) => {
    let index = 0;
    try {
      const source = await ensureChapterSource({
        path,
        chapter: chapter ?? 1,
        voice: voiceRef.current || "",
        index: 0,
        loadBundle: loadBundle as never,
        onNotice: setNotice,
        cancelled: () => false,
        reload: forgetBundle,
      });
      index = adoptIndex(source?.meta?.items, position);
    } catch {
      // No manifest for this chapter: start it from the top rather than stay
      // silent. The card is still on the right chapter, which is the point.
      index = 0;
    }
    nativeStop();
    await playFrom(index);
  }, [chapter, forgetBundle, loadBundle, path, playFrom, setNotice, voiceRef]);
}
