/**
 * Where the reader is inside the chapter, as a share of the scrollable span.
 *
 * The chapter lives in an iframe, so its scroll offset has to be read from the
 * frame's own `contentWindow`. The share (0…1) is what gets saved: it survives
 * a change of type size, window width or font, where a pixel offset would point
 * at a different line — and reopening the book then lands on the paragraph the
 * reader left, not on the top of an 11 000-character chapter.
 *
 * No `mode`-specific component state: paged reading scrolls sideways, so the
 * same share is computed from `scrollLeft`. Recording happens while read-aloud
 * is playing too — the reader may well be scrolling ahead of the voice, and
 * that is the position they expect back.
 */
import { useEffect, useRef, type RefObject } from "react";
import { scrollRatio } from "../../../lib/readerProgress.mjs";
import type { BlockMap } from "../readerDom";

export type ScrollAnchor = { sc: number };

/** The element that scrolls. Paged mode lays the chapter out in columns inside
 *  `.rd-content` and scrolls *that*; the document itself never moves, so reading
 *  the document there always answered "top of the chapter". */
function scrollerOf(doc: Document | null | undefined, mode: "scroll" | "page"): HTMLElement | null {
  const view = (doc?.scrollingElement || doc?.documentElement) as HTMLElement | null;
  if (mode !== "page") return view;
  return doc?.querySelector<HTMLElement>(".rd-content") ?? view;
}

export function useReaderScroll({
  frameRef,
  frameReady,
  chapter,
  mode,
  onScroll,
}: {
  frameRef: RefObject<HTMLIFrameElement | null>;
  frameReady: number;
  chapter: number | null;
  mode: "scroll" | "page";
  /** Called with the new share whenever it moves; paints the progress bar
   *  without re-rendering the page. */
  onScroll?: (sc: number) => void;
}) {
  const anchorRef = useRef<ScrollAnchor>({ sc: 0 });
  // True while the saved position is out of date; the sync loop clears it.
  const dirtyRef = useRef(false);

  // The share belongs to one chapter: carried over, it was saved as the place
  // inside the next one.
  useEffect(() => {
    anchorRef.current = { sc: 0 };
    dirtyRef.current = false;
  }, [chapter]);

  useEffect(() => {
    if (!frameReady || !chapter) return;
    const win = frameRef.current?.contentWindow ?? null;
    const doc = frameRef.current?.contentDocument ?? null;
    if (!win || !doc) return;
    let frame = 0;
    const measure = () => {
      frame = 0;
      const view = scrollerOf(doc, mode);
      if (!view) return;
      const sc = mode === "page"
        ? scrollRatio({ scrollTop: view.scrollLeft, scrollHeight: view.scrollWidth, clientHeight: view.clientWidth })
        : scrollRatio({ scrollTop: view.scrollTop, scrollHeight: view.scrollHeight, clientHeight: view.clientHeight });
      if (Math.abs(sc - anchorRef.current.sc) < 0.002) return;
      anchorRef.current = { sc };
      dirtyRef.current = true;
      onScroll?.(sc);
    };
    // One measurement per frame: a scroll fires dozens of events, and each one
    // would otherwise force a layout of a 500-paragraph document.
    const onFrame = () => {
      if (!frame) frame = requestAnimationFrame(measure);
    };
    // Capture: the paged column box scrolls, and that event does not bubble.
    win.addEventListener("scroll", onFrame, { passive: true, capture: true });
    // The document may already be scrolled (a restored position, a fragment
    // link), so record where it is now rather than where it started.
    measure();
    return () => {
      win.removeEventListener("scroll", onFrame, { capture: true });
      if (frame) cancelAnimationFrame(frame);
    };
  }, [chapter, frameReady, frameRef, mode, onScroll]);

  return { anchorRef, dirtyRef };
}

/** Scroll the chapter document to `sc`, instantly. Paged mode scrolls sideways. */
export function applyScrollRatio(frame: HTMLIFrameElement | null, mode: "scroll" | "page", sc: number) {
  const doc = frame?.contentDocument;
  const view = scrollerOf(doc, mode);
  if (!view) return false;
  const share = Math.min(1, Math.max(0, Number(sc) || 0));
  if (mode === "page") {
    const span = view.scrollWidth - view.clientWidth;
    if (span <= 0) return false;
    // The page turn animates through CSS `scroll-behavior`; restoring a place
    // must not slide through half a chapter to reach it.
    const behavior = view.style.scrollBehavior;
    view.style.scrollBehavior = "auto";
    view.scrollLeft = Math.round(span * share);
    view.style.scrollBehavior = behavior;
    return true;
  }
  const span = view.scrollHeight - view.clientHeight;
  if (span <= 0) return false;
  view.scrollTop = Math.round(span * share);
  return true;
}

/** The paragraph at (or just above) the top of the viewport.
 *
 *  Read from the block map instead of the DOM because the map already knows
 *  which item each element is; the scan stops at the first block below the
 *  viewport instead of measuring the whole chapter. */
export function itemAtScroll(
  doc: Document | null | undefined,
  blocks: BlockMap,
  mode: "scroll" | "page" = "scroll",
): number | null {
  const view = scrollerOf(doc, mode);
  if (!doc || !view) return null;
  let found: number | null = null;
  if (mode === "page") {
    // Columns run sideways: everything already read ends left of the page.
    const left = view.getBoundingClientRect().left;
    for (const [item, element] of blocks.byItem) {
      if (element.getBoundingClientRect().right > left + 1) return item;
      found = item;
    }
    return found;
  }
  // Block rects are measured from the viewport already. Adding the document's
  // own rect (which moves up as the page scrolls) cancelled the scroll out, and
  // the answer was the chapter's first paragraph wherever the reader was.
  const top = 24;
  for (const [item, element] of blocks.byItem) {
    const rect = element.getBoundingClientRect();
    if (rect.bottom < top - 24) {
      found = item;
      continue;
    }
    if (rect.top > top) return found ?? item;
    found = item;
  }
  return found;
}
