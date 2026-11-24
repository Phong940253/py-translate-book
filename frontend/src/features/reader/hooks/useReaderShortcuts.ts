/**
 * The reader's keyboard map.
 *
 * Only the two arrows existed at first, which made the reader the one screen
 * where a keyboard could not do what the buttons do. Space/T/N/"/" are what a
 * reading app is expected to answer, and "?" lists them.
 */
import { useEffect, type RefObject } from "react";
import type { PanelName } from "../panels/PanelName";
import type { useReaderTts } from "../useReaderTts";

export function useReaderShortcuts({
  chapter,
  mode,
  frameRef,
  frameReady,
  tts,
  openPanel,
  setShortcutsOpen,
  goChapter,
  turnPage,
  scrollReading,
  onZoom,
  onBookmark,
  anyPanelOpen,
}: {
  chapter: number | null;
  mode: "scroll" | "page";
  frameRef: RefObject<HTMLIFrameElement | null>;
  frameReady: number;
  tts: ReturnType<typeof useReaderTts>;
  openPanel: (panel: PanelName | null) => void;
  setShortcutsOpen: (open: boolean) => void;
  goChapter: (n: number) => void;
  turnPage: (delta: number) => void;
  scrollReading: (direction: -1 | 1) => void;
  /** Bigger / smaller / back to the default type size. */
  onZoom: (direction: -1 | 0 | 1) => void;
  onBookmark: () => void;
  anyPanelOpen: boolean;
}) {
  useEffect(() => {
    /**
     * Keyboard shortcuts.
     *
     * ↓/↑ scroll the page (the iframe keeps the focus, so the browser cannot do
     * it for us): a reader pressing an arrow wants to read on, not to leave the
     * chapter.
     */
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      if (!chapter) return;
      switch (event.key) {
        case "ArrowLeft":
          event.preventDefault();
          if (mode === "page") turnPage(-1);
          else goChapter(chapter - 1);
          break;
        case "ArrowRight":
          event.preventDefault();
          if (mode === "page") turnPage(1);
          else goChapter(chapter + 1);
          break;
        case "ArrowUp":
          event.preventDefault();
          scrollReading(-1);
          break;
        case "ArrowDown":
          event.preventDefault();
          scrollReading(1);
          break;
        case " ":
          event.preventDefault();
          tts.toggle();
          break;
        case "+":
        case "=":
          // "+" needs Shift on most layouts and arrives as "=" without it.
          event.preventDefault();
          onZoom(1);
          break;
        case "-":
        case "_":
          event.preventDefault();
          onZoom(-1);
          break;
        case "0":
          event.preventDefault();
          onZoom(0);
          break;
        case "b":
        case "B":
          event.preventDefault();
          onBookmark();
          break;
        case "t":
        case "T":
          event.preventDefault();
          openPanel("toc");
          break;
        case "/":
          event.preventDefault();
          openPanel("search");
          break;
        case "n":
        case "N":
          event.preventDefault();
          openPanel("annotations");
          break;
        case "?":
          event.preventDefault();
          setShortcutsOpen(true);
          break;
        case "Escape":
          if (anyPanelOpen) {
            event.preventDefault();
            openPanel(null);
          }
          break;
        default:
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    // The chapter text lives in an iframe: clicking it moves the focus out of
    // this document, and without the second listener every shortcut above stops
    // answering — ↓ would fall back to the browser's own 40 px nudge instead of
    // one page step.
    const win = frameRef.current?.contentWindow ?? null;
    win?.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      win?.removeEventListener("keydown", onKey);
    };
  }, [anyPanelOpen, chapter, frameReady, frameRef, goChapter, mode, onBookmark, onZoom, openPanel,
      scrollReading, setShortcutsOpen, tts, turnPage]);
}
