/**
 * The reading position, shared between devices.
 *
 * The position lives in `<book>.reader.json` on the server, so a phone and a
 * desktop reading the same book write to one file. Two rules make that safe:
 *
 * * a save carries only `pos` and `settings` — the server merges, so a stale
 *   copy on this device cannot revert the other one's progress;
 * * following the other device is **forward only**. Jumping backwards would
 *   undo the page this reader just opened, so a backward move waits for this
 *   device to save next.
 *
 * Polling is what turns the file into actual sync: without it each device only
 * saw the position it had when the page was opened.
 */
import { useCallback, useEffect, useLayoutEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getReaderState, saveReaderState, type ReaderMeta, type ReaderState } from "../../../lib/api";
import { clamp } from "../../../lib/num";
import { itemAtScroll } from "./useReaderScroll";
import { positionToSave } from "./readingPosition.mjs";
import { onFrameEvents } from "./frameEvents";
import { t } from "../../../lib/i18n";
import { useToast } from "../../../lib/toast";
import type { ReaderSettings } from "../settings";
import type { BlockMap } from "../readerDom";

export function useReaderSync({
  path,
  chapter,
  setChapter,
  meta,
  settings,
  currentItem,
  total,
  autoPlayRef,
  scAnchorRef,
  scDirtyRef,
  blocksRef,
  frameRef,
  frameReady,
  loadedChapterRef,
  currentPart,
  listening,
}: {
  path: string;
  chapter: number | null;
  setChapter: (n: number) => void;
  meta?: ReaderMeta;
  settings: ReaderSettings;
  currentItem: number | null;
  total: number;
  autoPlayRef: React.RefObject<boolean>;
  /** Share of the chapter's scrollable span, written by `useReaderScroll`. */
  scAnchorRef: React.RefObject<{ sc: number }>;
  /** Set while the scroll position has moved since the last save. */
  scDirtyRef: React.RefObject<boolean>;
  blocksRef: React.RefObject<BlockMap>;
  frameRef: React.RefObject<HTMLIFrameElement | null>;
  /** Moves when the chapter's document loads. */
  frameReady: number;
  /** The chapter whose document is on screen; `null` while one is loading. */
  loadedChapterRef: React.RefObject<number | null>;
  /** Sentence inside `currentItem`, from the read-aloud playhead. */
  currentPart: number;
  /** The voice is running (not paused): the next visit may start it again. */
  listening: boolean;
}) {
  const queryClient = useQueryClient();
  const toast = useToast();

  // Reading state is shared: it lives in `<book>.reader.json` on the server, so
  // a phone and a desktop reading the same book write to one file. Polling it is
  // what turns that file into actual sync — without the poll each device only
  // saw the position it had when the page was opened, and its debounced save
  // (built on that stale copy) could overwrite the other device's progress.
  const stateQuery = useQuery({
    queryKey: ["reader-state", path],
    queryFn: () => getReaderState(path),
    enabled: Boolean(path),
    staleTime: 0,
    refetchInterval: 8_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });

  // --- two-device sync ---------------------------------------------------
  // The state sidecar is shared, so the only missing piece was noticing it: this
  // device polls it (15 s and on focus) and follows the other one forward.
  const lastInteractionRef = useRef(0);
  const handledRevRef = useRef(0);
  const pendingRemoteRef = useRef<{ rev: number; ch: number } | null>(null);

  useEffect(() => {
    const mark = () => { lastInteractionRef.current = Date.now(); };
    const events = ["pointerdown", "keydown", "wheel", "touchstart"];
    for (const name of events) window.addEventListener(name, mark, { passive: true, capture: true });
    return () => {
      for (const name of events) window.removeEventListener(name, mark, { capture: true });
    };
  }, []);

  // The book itself is another document: without this, somebody scrolling it
  // looked idle and was moved to the other device's chapter mid-page. Only real
  // gestures count; read-aloud scrolls the frame by itself.
  useEffect(() => onFrameEvents(
    frameRef.current,
    ["pointerdown", "keydown", "wheel", "touchstart"],
    () => { lastInteractionRef.current = Date.now(); },
  ), [frameReady, frameRef]);

  // Applying a jump mid-sentence is worse than a small delay: wait until this
  // device has been untouched for 30 s (it is the one the user is not reading).
  const applyRemotePosition = useCallback(() => {
    const pending = pendingRemoteRef.current;
    if (!pending || !meta) return;
    if (Date.now() - lastInteractionRef.current < 30_000) return;
    pendingRemoteRef.current = null;
    handledRevRef.current = pending.rev;
    autoPlayRef.current = false;
    setChapter(clamp(pending.ch, 1, meta.total));
    toast.info(t("Đã đồng bộ vị trí đọc từ thiết bị khác: chương {n}", { n: pending.ch }));
  }, [meta, toast]);

  useEffect(() => {
    const remote = stateQuery.data;
    if (!remote?.rev || !chapter || !meta) return;
    if (remote.rev === handledRevRef.current) return;
    const remoteCh = Number(remote.pos?.ch) || 0;
    if (!remoteCh) return;
    // Only forward: following the other device backwards would undo a page the
    // reader here just opened. Backward moves wait for this device to save next.
    if (remoteCh <= chapter) {
      handledRevRef.current = remote.rev;
      pendingRemoteRef.current = null;
      return;
    }
    pendingRemoteRef.current = { rev: remote.rev, ch: remoteCh };
    applyRemotePosition();
  }, [stateQuery.data, chapter, meta, applyRemotePosition]);

  useEffect(() => {
    // The refetch interval is the background path; coming back to this tab is the
    // moment the user expects it to be current, so ask right away.
    const onVisibility = () => {
      if (document.visibilityState !== "visible") return;
      lastInteractionRef.current = Date.now() - 60_000;
      void stateQuery.refetch();
      applyRemotePosition();
    };
    const retry = window.setInterval(applyRemotePosition, 4_000);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("focus", onVisibility);
    return () => {
      window.clearInterval(retry);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("focus", onVisibility);
    };
  }, [applyRemotePosition, stateQuery]);

  // Latest position this device saw (own or the other device's), so a save keeps
  // fields like `item` that this write is not about.
  const knownPosRef = useRef<ReaderState["pos"]>({});
  useEffect(() => {
    // Also when it is empty: another book's position is not this one's.
    knownPosRef.current = stateQuery.data?.pos ?? {};
  }, [path, stateQuery.data?.pos]);

  // Nothing is written before the saved position is known, or the write would
  // be what "Đọc tiếp" then restores.
  const stateKnown = !stateQuery.isPending;
  const saveQueuedRef = useRef(false);
  const saveNow = useCallback((leaving = false) => {
    saveQueuedRef.current = false;
    if (!chapter || !path || !stateKnown) return;
    scDirtyRef.current = false;
    const pos = positionToSave({
      known: knownPosRef.current,
      chapter,
      total,
      // The place inside the chapter. Reopening the book used to put the
      // reader back at the top of it, which on an 11 000-character chapter is
      // about 26 phone screens away from where they stopped.
      sc: scAnchorRef.current?.sc ?? 0,
      settled: loadedChapterRef.current === chapter,
      // The paragraph: the one being read aloud, or the one at the top of the
      // viewport when the reader is scrolling in silence.
      spokenItem: currentItem,
      spokenPart: currentPart,
      listening,
      itemInView: currentItem == null
        ? itemAtScroll(frameRef.current?.contentDocument, blocksRef.current, settings.mode)
        : null,
    });
    knownPosRef.current = pos;
    // Reopening the book from the library starts from this cache, before the
    // server answers.
    queryClient.setQueryData<ReaderState>(["reader-state", path], (old) => (old ? { ...old, pos } : old));
    // The server merges, so sending only `pos` + `settings` cannot revert
    // anything the other device saved.
    void saveReaderState(path, { pos, settings }, leaving).catch(() => undefined);
  }, [blocksRef, chapter, currentItem, currentPart, frameRef, listening, loadedChapterRef, path,
      queryClient, scAnchorRef, scDirtyRef, settings, stateKnown, total]);

  // The last few seconds before leaving are the ones that matter most, and both
  // timers below die with the page. The ref is written after commit, so while a
  // book is being closed it still holds the closure that belongs to it.
  const saveNowRef = useRef(saveNow);
  useEffect(() => { saveNowRef.current = saveNow; });
  useEffect(() => {
    const flush = () => {
      if (saveQueuedRef.current || scDirtyRef.current) saveNowRef.current(true);
    };
    const onHidden = () => { if (document.visibilityState === "hidden") flush(); };
    window.addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", onHidden);
    return () => {
      window.removeEventListener("pagehide", flush);
      document.removeEventListener("visibilitychange", onHidden);
    };
  }, [scDirtyRef]);
  // A layout cleanup runs while the iframe still exists; an ordinary one runs
  // after it is gone and could not tell which paragraph was on screen.
  useLayoutEffect(() => () => {
    if (saveQueuedRef.current || scDirtyRef.current) saveNowRef.current(true);
  }, [path, scDirtyRef]);

  useEffect(() => {
    if (!chapter || !path || !stateKnown) return;
    saveQueuedRef.current = true;
    const timer = window.setTimeout(() => saveNow(), 300);
    return () => window.clearTimeout(timer);
    // `total` only decides the percentage; re-saving on every chapter is enough.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chapter, path, settings, currentItem, currentPart, listening, stateKnown]);

  // Scrolling does not re-render anything, so nothing would save the new place
  // inside the chapter. A slow tick does: four seconds of scrolling costs one
  // write, and a reader who leaves right after scrolling still has the position
  // saved (the interval also runs during read-aloud by design — scrolling ahead
  // of the voice is a position worth keeping).
  useEffect(() => {
    if (!chapter || !path) return;
    const timer = window.setInterval(() => {
      if (scDirtyRef.current) saveNow();
    }, 4_000);
    return () => window.clearInterval(timer);
  }, [chapter, path, saveNow, scDirtyRef]);

  return { stateQuery, applyRemotePosition };
}
