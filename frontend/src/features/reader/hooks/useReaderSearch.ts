/**
 * Searching a book (or the open chapter) and walking the hits.
 *
 * A book-wide hit lands in a *different* chapter, so the query cannot be applied
 * immediately: the mark-up has to wait for the new chapter to render into the
 * iframe. `pendingQuery` carries the query across that navigation, and the
 * effect below applies it once `chapter` and the frame agree.
 */
import { useCallback, useEffect, useState } from "react";
import { searchReaderBook, type ReaderSearchHit } from "../../../lib/api";
import { t } from "../../../lib/i18n";
import { useToast } from "../../../lib/toast";
import { clearQueryMarks, focusQueryHit, highlightQuery, type BlockMap } from "../readerDom";

export function useReaderSearch({
  path,
  chapter,
  frameReady,
  frameRef,
  blocksRef,
  goChapter,
  closePanel,
}: {
  path: string;
  chapter: number | null;
  frameReady: number;
  frameRef: React.RefObject<HTMLIFrameElement | null>;
  blocksRef: React.RefObject<BlockMap>;
  goChapter: (ch: number) => void;
  closePanel: () => void;
}) {
  const toast = useToast();
  const [scope, setScope] = useState<"book" | "chapter">("book");
  const [q, setQ] = useState("");
  const [result, setResult] = useState<ReaderSearchHit | null>(null);
  const [busy, setBusy] = useState(false);
  const [chapterHits, setChapterHits] = useState<HTMLElement[]>([]);
  const [hitIndex, setHitIndex] = useState(0);
  const [pendingQuery, setPendingQuery] = useState<{ q: string; ch: number } | null>(null);

  const run = useCallback(async () => {
    const query = q.trim();
    if (!query || !path) return;
    setBusy(true);
    setResult(null);
    try {
      if (scope === "chapter") {
        const hits = highlightQuery(frameRef.current, blocksRef.current, query);
        setChapterHits(hits);
        setHitIndex(0);
        if (hits[0]) focusQueryHit(hits[0]);
        setResult({ query, total: hits.length, truncated: false, chapters: [] });
      } else {
        const found = await searchReaderBook(path, query);
        setResult(found);
        clearQueryMarks(frameRef.current?.contentDocument);
        setChapterHits([]);
      }
    } catch (error) {
      setResult({ query, total: 0, truncated: false, chapters: [] });
      setBusy(false);
      toast.error(error instanceof Error ? error.message : t("Tìm kiếm thất bại."));
      return;
    }
    setBusy(false);
  }, [blocksRef, frameRef, path, q, scope, toast]);

  /** Forget the marks and the hits of the open chapter. The panel's last result
   *  list survives: it is what the reader sees when they reopen the panel after
   *  jumping to a hit. `clearResult` is for the "Xoá dấu" button, which means
   *  "I am done with this search".
   *  `opening` is the chapter being opened: a query waiting for exactly that
   *  chapter is why the page is moving there, so it stays. */
  const reset = useCallback((clearResult = false, opening: number | null = null) => {
    setChapterHits([]);
    setHitIndex(0);
    setPendingQuery((pending) => (pending && pending.ch === opening ? pending : null));
    if (clearResult) setResult(null);
  }, []);

  /** Jump to a book-wide hit: mark the query once its chapter is on screen. */
  const goto = useCallback((ch: number) => {
    const query = q.trim();
    if (!query) return;
    setPendingQuery({ q: query, ch });
    closePanel();
    if (ch !== chapter) goChapter(ch);
  }, [chapter, closePanel, goChapter, q]);

  useEffect(() => {
    if (!pendingQuery || !frameReady || chapter == null || chapter !== pendingQuery.ch) return;
    const hits = highlightQuery(frameRef.current, blocksRef.current, pendingQuery.q);
    setChapterHits(hits);
    setHitIndex(0);
    if (hits[0]) focusQueryHit(hits[0]);
    setPendingQuery(null);
  }, [blocksRef, chapter, frameReady, frameRef, pendingQuery]);

  return {
    scope,
    setScope,
    q,
    setQ,
    result,
    busy,
    chapterHits,
    setChapterHits,
    hitIndex,
    setHitIndex,
    run,
    goto,
    reset,
  };
}
