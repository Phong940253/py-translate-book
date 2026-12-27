/**
 * Take over a chapter the reading service already moved into.
 *
 * `PlaybackService` queues the next chapters so reading survives a frozen
 * WebView, and that queue crosses the boundary on its own. The page then has to
 * put the *right text* under a voice that is already talking — which is not a
 * new session:
 *
 *  - the audio is fine where it is, so nothing here stops or restarts it. The
 *    first version did (`nativeStop()` + replay), and on a phone the chapter
 *    went silent: the service was killed, then the new render was still loading.
 *  - the card and the sentence highlight cannot come from `playBundle` (that
 *    painter belongs to a session the page started), so a small pump of its own
 *    reads the service's playhead every 250 ms and paints the paragraph it maps
 *    to (`adoptIndex` over the chapter's own manifest).
 *  - ownership is checked every tick: a real press ("Đoạn sau", pause, stop)
 *    bumps the token and this pump lets go instead of fighting the new session.
 */
import { useCallback, useRef } from "react";

import { adoptIndex, queueAfter } from "./followService.mjs";
import { ensureChapterSource } from "./chapterSource";
import { nativeExtendQueue, nativeState } from "./nativeAudio";
import { chapterAudioUrl } from "../../../lib/api/tts";
import { itemProgress, partAt } from "../../../lib/ttsTimeline.mjs";
import { highlightParagraph, highlightSentence, type BlockMap } from "../readerDom";

/** Same cadence as the native adapter's own polling. */
const PAINT_MS = 250;

export function useServiceAdopt(options: {
  chapter: number | null;
  total: number | null;
  path: string;
  voiceRef: React.RefObject<string>;
  loadBundle: (chapter: number, voice: string, from?: number) => Promise<unknown>;
  forgetBundle: () => void;
  setNotice: (text: string) => void;
  frameRef: React.RefObject<HTMLIFrameElement | null>;
  blocksRef: React.RefObject<BlockMap>;
  autoScrollRef: React.RefObject<boolean>;
  tokenRef: React.RefObject<number>;
  setState: (state: "idle" | "loading" | "playing" | "paused") => void;
  setCurrentItem: (item: number | null) => void;
  setCurrentPart?: (part: number) => void;
}) {
  const {
    chapter, total, path, voiceRef, loadBundle, forgetBundle, setNotice,
    frameRef, blocksRef, autoScrollRef, tokenRef, setState, setCurrentItem,
    setCurrentPart,
  } = options;
  const timerRef = useRef(0);

  /** Stop the pump without touching the voice. */
  const stopPainting = useCallback(() => {
    if (timerRef.current) window.clearInterval(timerRef.current);
    timerRef.current = 0;
  }, []);

  const adopt = useCallback(async (position: number) => {
    const chapterNow = chapter ?? 1;
    type BundleItem = {
      i: number; start: number; dur: number; parts: number[][];
      bstart?: number; blen?: number;
    };
    let items: BundleItem[] = [];
    // The manifest can take seconds. Whatever the reader pressed meanwhile (a
    // stop, another chapter) owns the session by then.
    const before = tokenRef.current;
    try {
      const source = await ensureChapterSource({
        path,
        chapter: chapterNow,
        voice: voiceRef.current || "",
        index: 0,
        loadBundle: loadBundle as never,
        onNotice: setNotice,
        cancelled: () => before !== tokenRef.current,
        reload: forgetBundle,
      });
      items = (source?.meta?.items || []) as BundleItem[];
    } catch {
      // No manifest yet: the chapter is right, the card just cannot follow.
      items = [];
    }
    if (before !== tokenRef.current) return;

    // Keep the service supplied: the queue it was started with is two deep, and
    // a queue that runs dry ends the session ("read-aloud stopped after a few
    // chapters"). Refilling on every followed chapter makes a screen-on listen
    // last as long as the book.
    nativeExtendQueue(queueAfter(chapterNow, total).map((next) => ({
      url: chapterAudioUrl(path, next, voiceRef.current || null),
      chapter: next,
    })));

    // Take the painter slot from whatever session was painting before (the
    // chapter it belonged to is not on screen any more).
    const run = tokenRef.current + 1;
    tokenRef.current = run;
    stopPainting();
    setState("playing");
    setCurrentItem(adoptIndex(items, position));

    let last = -1;
    let lastPart = -1;
    const tick = () => {
      if (run !== tokenRef.current) {
        stopPainting();
        return;
      }
      const state = nativeState();
      if (!state || !state.active) {
        stopPainting();
        setState("idle");
        return;
      }
      if (items.length === 0) return;
      const seconds = Number(state.position) || 0;
      const item = adoptIndex(items, seconds);
      const entry = items.find((each) => Number(each.i) === item);
      const doc = frameRef.current?.contentDocument || null;
      const element = blocksRef.current?.byItem?.get(item) || null;
      if (item !== last) {
        last = item;
        lastPart = -1;
        setCurrentItem(item);
        highlightParagraph(doc, element, autoScrollRef.current);
      }
      // The sentence inside the paragraph is a highlight of its own: painting
      // only the band left the reader with a paragraph mark and no words after
      // a chapter was followed — reported as "segment highlight is gone".
      if (!entry?.parts?.length) return;
      const parts = entry.parts.filter((span) => Array.isArray(span) && span.length >= 2);
      if (!parts.length) return;
      const part = partAt(entry, itemProgress({
        item: entry, byBytes: false, bytes: 0, seconds,
      }));
      if (part === lastPart) return;
      lastPart = part;
      setCurrentPart?.(part);
      const span = entry.parts[part];
      if (span) highlightSentence(doc, element, span[0], span[1]);
    };
    tick();
    timerRef.current = window.setInterval(tick, PAINT_MS);
  }, [autoScrollRef, blocksRef, chapter, total, forgetBundle, frameRef, loadBundle,
      setCurrentItem, setCurrentPart, setNotice, setState, stopPainting, tokenRef,
      voiceRef, path]);

  return { adopt, stopPainting };
}
