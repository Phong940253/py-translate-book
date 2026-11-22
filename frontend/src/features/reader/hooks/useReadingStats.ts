/**
 * Reading statistics: one session per open book, one "read" mark per chapter.
 *
 * Time is counted only while the tab is visible, in whole seconds, and flushed
 * every 15 s and on hide — counting wall-clock time would credit a book with
 * every hour the tab spent in the background.
 */
import { useEffect, useRef } from "react";
import type { ReaderMeta } from "../../../lib/api";
import { markChapterRead, markChapterVisit, recordReading, startReadingSession } from "../../../lib/readingStats";

export function useReadingStats({ path, meta, chapter }: {
  path: string;
  meta?: ReaderMeta;
  chapter: number | null;
}) {
  const statsPathRef = useRef<string | null>(null);
  const statsTickRef = useRef(Date.now());
  const statsChaptersRef = useRef(new Set<string>());

  useEffect(() => {
    if (!path || !meta || !chapter) return;
    if (statsPathRef.current !== path) {
      startReadingSession({
        path,
        title: meta.title,
        author: meta.author,
        totalChapters: meta.total,
      });
      statsPathRef.current = path;
      statsTickRef.current = Date.now();
      statsChaptersRef.current = new Set();
    }

    const chapterKey = `${path}:${chapter}`;
    if (!statsChaptersRef.current.has(chapterKey)) {
      statsChaptersRef.current.add(chapterKey);
      markChapterRead(path);
      markChapterVisit(path, chapter);
    }

    const flush = () => {
      const now = Date.now();
      const elapsed = Math.min(30, Math.max(0, (now - statsTickRef.current) / 1000));
      statsTickRef.current = now;
      if (document.visibilityState !== "visible" || elapsed < 1) return;
      recordReading({
        path,
        title: meta.title,
        author: meta.author,
        seconds: elapsed,
        chapter,
        totalChapters: meta.total,
      });
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") statsTickRef.current = Date.now();
      else flush();
    };
    const timer = window.setInterval(flush, 15_000);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      flush();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [chapter, meta, path]);
}
