/**
 * Reading statistics: one session per open book, one "read" mark per chapter.
 *
 * Time is credited only for intervals the reader was actually reading: the tab
 * visible *and* focused, and either a sign of life (scroll, key, tap) within the
 * last two minutes or audio playing. Counting every visible interval credited
 * hours to a chapter nobody touched — see `lib/readingTime.mjs`.
 */
import { useEffect, useRef } from "react";
import type { ReaderMeta } from "../../../lib/api";
import { markChapterRead, markChapterVisit, recordReading, startReadingSession } from "../../../lib/readingStats";
import { creditSeconds } from "../../../lib/readingTime.mjs";

/** Events that mean "the reader is here". Passive, cheap, no re-render. */
const ACTIVITY_EVENTS = ["pointerdown", "keydown", "wheel", "touchstart", "scroll"] as const;

/** While audio is playing the reader is listening, not idling. */
export function useReadingStats({ path, meta, chapter, playing = false }: {
  path: string;
  meta?: ReaderMeta;
  chapter: number | null;
  playing?: boolean;
}) {
  const statsPathRef = useRef<string | null>(null);
  const statsTickRef = useRef(Date.now());
  const statsChaptersRef = useRef(new Set<string>());
  const activityRef = useRef(Date.now());
  const playingRef = useRef(playing);
  playingRef.current = playing;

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
      const seconds = creditSeconds({
        now,
        tick: statsTickRef.current,
        lastActivity: activityRef.current,
        playing: playingRef.current,
      });
      statsTickRef.current = now;
      // A visible-but-unfocused window is a background tab in disguise: the
      // reader can be in another app with the page still on screen.
      if (document.visibilityState !== "visible") return;
      if (!playingRef.current && !document.hasFocus()) return;
      if (seconds <= 0) return;
      recordReading({
        path,
        title: meta.title,
        author: meta.author,
        seconds,
        chapter,
        totalChapters: meta.total,
      });
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        statsTickRef.current = Date.now();
        activityRef.current = Date.now();
      } else {
        flush();
      }
    };
    const onActivity = () => {
      activityRef.current = Date.now();
      // Coming back after a long silence: the interval before this sign of life
      // was not reading time, so start measuring from here.
      if (Date.now() - statsTickRef.current > 30_000) statsTickRef.current = Date.now();
    };
    for (const name of ACTIVITY_EVENTS) {
      window.addEventListener(name, onActivity, { passive: true });
    }
    const timer = window.setInterval(flush, 15_000);
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("focus", onActivity);
    return () => {
      flush();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("focus", onActivity);
      for (const name of ACTIVITY_EVENTS) window.removeEventListener(name, onActivity);
    };
  }, [chapter, meta, path]);
}
