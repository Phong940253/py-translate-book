import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  chapterAudioUrl,
  getChapterAudioMeta,
  getTtsStatus,
  synthesizeTts,
  synthesizeTtsStream,
  type ChapterAudioMeta,
} from "../../lib/api";
import {
  bytePosition as bytePositionOf,
  cardIndex,
  firstItemAt,
  hasByteTable,
  itemProgress,
  partAt,
  secondPosition as secondPositionOf,
  timelineTotal,
} from "../../lib/ttsTimeline.mjs";
import {
  clearMarks,
  highlightParagraph,
  highlightSentence,
  type BlockMap,
  type ReaderItem,
} from "./readerDom";
import { useChapterBundle } from "./audio/useChapterBundle";
import { useMediaSession } from "./audio/useMediaSession";
import { useParagraphAudio } from "./audio/useParagraphAudio";

import type { TtsState } from "./audio/ttsTypes";

const VOICE_KEY = "v2.tts.voice";
const RATE_KEY = "v2.tts.rate";

/** Paragraphs buffered around the playing one so playback never waits on the
 *  network mid-chapter (the whole point of preloading the stream). */
const PREFETCH_AHEAD = 3;
// How long a resume gives its seek to take effect before deciding the playhead
// really is back at the start of the file.
const RESUME_GRACE_MS = 1200;

/**
 * Notice a resume that restarted the file instead of continuing it.
 *
 * Desktop browsers keep the playhead of a paused element, so restoring it with
 * `currentTime` works there. A phone lets the element drop its media resource
 * (Android Chrome at about half a minute, iOS under memory pressure): the
 * playhead comes back at 0 and the seek back is a request the browser may
 * refuse without telling anyone — the reader then hears the chapter from its
 * first second while the card sits on the paused paragraph.
 *
 * Nothing observable says in advance whether a seek survived, so it is checked
 * afterwards: within `RESUME_GRACE_MS` playback must reach the saved position,
 * otherwise `repair()` is called to start a file that *begins* at the
 * paragraph (a fresh request, not a jump inside a loaded one).
 */
function watchRestarted(audio: HTMLAudioElement, target: number, isLive: () => boolean, repair: () => void) {
  const startedAt = Date.now();
  const tick = () => {
    if (!isLive()) return;
    if (audio.currentTime >= target - 1.5) return; // the seek took effect
    if (Date.now() - startedAt >= RESUME_GRACE_MS) {
      repair();
      return;
    }
    window.setTimeout(tick, 150);
  };
  window.setTimeout(tick, 150);
}

function storedVoice() {
  try {
    return localStorage.getItem(VOICE_KEY) || "";
  } catch {
    return "";
  }
}

function storedRate() {
  try {
    const value = Number(localStorage.getItem(RATE_KEY));
    if (Number.isFinite(value) && value >= 0.6 && value <= 2) return value;
  } catch {
    // ignore
  }
  return 1;
}

export function useReaderTts({
  path = "",
  chapter,
  items,
  frameRef,
  blocksRef,
  autoScroll = true,
  onEnd,
  bookTitle = "",
  author = null,
  onNextChapter,
  onPrevChapter,
}: {
  /** EPUB path of the open book (chapter-audio is per file). */
  path?: string;
  chapter: number | null;
  items: ReaderItem[];
  frameRef: React.RefObject<HTMLIFrameElement | null>;
  blocksRef: React.RefObject<BlockMap>;
  autoScroll?: boolean;
  onEnd?: () => void;
  bookTitle?: string;
  author?: string | null;
  onNextChapter?: () => void;
  onPrevChapter?: () => void;
}) {
  const [state, setState] = useState<TtsState>("idle");
  const stateRef = useRef(state);
  const pauseRef = useRef<() => void>(() => undefined);
  const resumeRef = useRef<() => void>(() => undefined);
  const stopRef = useRef<() => void>(() => undefined);
  const seekRef = useRef<(direction: -1 | 1) => void>(() => undefined);
  const nextChapterRef = useRef<(() => void) | undefined>(onNextChapter);
  const prevChapterRef = useRef<(() => void) | undefined>(onPrevChapter);
  stateRef.current = state;
  const [error, setError] = useState("");
  const [currentItem, setCurrentItemState] = useState<number | null>(null);
  // Where a fresh "play" picks up after the session was torn down: the chapter
  // and paragraph the reader last heard. Reset on a chapter change.
  const [resumeItem, setResumeItem] = useState<number | null>(null);
  const [voice, setVoiceState] = useState(storedVoice);
  const [rate, setRateState] = useState(storedRate);
  const [debugText, setDebugText] = useState("");
  const [testing, setTesting] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const testAudioRef = useRef<HTMLAudioElement | null>(null);
  const tokenRef = useRef(0);
  const itemsRef = useRef(items);
  const voiceRef = useRef(voice);
  const rateRef = useRef(rate);
  const debugRef = useRef<{ at: number }>({ at: 0 });
  const pausedRef = useRef(false);
  const autoScrollRef = useRef(autoScroll);
  const chapterRef = useRef(chapter);
  const currentItemRef = useRef<number | null>(null);
  const resumeItemRef = useRef<number | null>(null);
  // Playhead at the moment of a pause. A pause long enough for the browser to
  // drop the media resource comes back with `currentTime === 0`, and `play()`
  // then restarts the chapter from its first second.
  // It also records *which paragraph* was being read: a resume that has to fetch
  // a fresh file must ask for that paragraph, not for whatever the card happens
  // to say after the resource was dropped (see `pause`).
  const pausedAtRef = useRef<{ src: string; time: number; item: number | null } | null>(null);
  // The media resource was released while it sat paused (`emptied`): the saved
  // playhead means nothing any more, the element will start at 0.
  const droppedRef = useRef(false);
  // `resume` is declared above `playFrom`, so it reaches it through a ref set
  // once the callback exists.
  const playFromRef = useRef<((index: number) => void) | null>(null);
  const playResolveRef = useRef<(() => void) | null>(null);
  const onEndRef = useRef<(() => void) | undefined>(onEnd);

  const setCurrentItem = useCallback((index: number | null) => {
    currentItemRef.current = index;
    setCurrentItemState(index);
    if (index != null) {
      resumeItemRef.current = index;
      setResumeItem(index);
    }
  }, []);

  useEffect(() => { itemsRef.current = items; }, [items]);
  useEffect(() => { voiceRef.current = voice; }, [voice]);
  const {
    paragraphAt,
    fetchParagraph,
    primeCache,
    paragraphAudio,
    resetBuffer,
    abortInflight,
  } = useParagraphAudio({ itemsRef, voiceRef });

  useEffect(() => { rateRef.current = rate; }, [rate]);
  useEffect(() => { autoScrollRef.current = autoScroll; }, [autoScroll]);
  useEffect(() => {
    chapterRef.current = chapter;
    // A resume point belongs to one chapter: after a chapter change the next
    // play starts at the top of the new one.
    resumeItemRef.current = null;
    setResumeItem(null);
    pausedAtRef.current = null;
  }, [chapter]);
  useEffect(() => { onEndRef.current = onEnd; }, [onEnd]);
  useEffect(() => { nextChapterRef.current = onNextChapter; }, [onNextChapter]);
  useEffect(() => { prevChapterRef.current = onPrevChapter; }, [onPrevChapter]);
  useEffect(() => { resetBuffer(); }, [chapter, resetBuffer]);

  const statusQuery = useQuery({
    queryKey: ["tts-status"],
    queryFn: getTtsStatus,
    refetchInterval: (query) => (query.state.data?.state === "ready" ? false : 2200),
    retry: 1,
    staleTime: 5_000,
  });
  const status = statusQuery.data;
  const voices = status?.voices || [];

  useEffect(() => {
    if (!voices.length) return;
    if (voice && voices.some((item) => item.id === voice)) return;
    const next = status?.default && voices.some((item) => item.id === status.default) ? status.default : voices[0].id;
    setVoiceState(next);
  }, [status?.default, voice, voices]);

  useEffect(() => {
    const audio = new Audio();
    audio.preload = "auto";
    audio.preservesPitch = true;
    audioRef.current = audio;
    // A phone releases the media resource of an element that sits idle long
    // enough. `emptied` is the only warning before the playhead reads 0 again,
    // and it lets "tiếp tục" skip a seek that is going to be refused instead of
    // playing the chapter over from its first second.
    const onEmptied = () => {
      if (pausedRef.current) droppedRef.current = true;
    };
    audio.addEventListener("emptied", onEmptied);
    return () => {
      tokenRef.current += 1;
      playResolveRef.current?.();
      audio.removeEventListener("emptied", onEmptied);
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      audioRef.current = null;
      testAudioRef.current?.pause();
      testAudioRef.current = null;
    };
  }, []);

  const clearLook = useCallback(() => {
    const doc = frameRef.current?.contentDocument;
    clearMarks(doc, "rd-tts-sent");
    for (const active of Array.from(doc?.querySelectorAll<HTMLElement>(".rd-tts-active") || [])) {
      active.classList.remove("rd-tts-active");
    }
  }, [frameRef]);

  const stop = useCallback(() => {
    // Keep the paragraph that was being read: the lock screen can send `stop`
    // during a pause (or the OS reclaims the session), and the next press of
    // play must continue there instead of at the paragraph the session opened
    // with — which is what made "tiếp tục" jump backwards after a long pause.
    resumeItemRef.current = currentItemRef.current ?? resumeItemRef.current;
    tokenRef.current += 1;
    abortInflight();
    pausedRef.current = false;
    playResolveRef.current?.();
    playResolveRef.current = null;
    pausedAtRef.current = null;
    const audio = audioRef.current;
    if (audio) {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
    }
    setState("idle");
    setCurrentItem(null);
    clearLook();
  }, [abortInflight, clearLook, setCurrentItem]);

  const pause = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || state !== "playing") return;
    pausedRef.current = true;
    droppedRef.current = false;
    pausedAtRef.current = {
      src: audio.currentSrc || audio.src,
      time: audio.currentTime,
      item: currentItemRef.current ?? resumeItemRef.current,
    };
    audio.pause();
    setState("paused");
  }, [state]);

  const resume = useCallback(() => {
    const audio = audioRef.current;
    if (!audio) return;
    pausedRef.current = false;
    setState("playing");
    const saved = pausedAtRef.current;
    const dropped = droppedRef.current;
    pausedAtRef.current = null;
    droppedRef.current = false;
    // Not `currentItemRef`: while the element sat with a released resource the
    // card can drift backwards (its position is computed from a `currentTime`
    // that has just been reset to 0). The paragraph recorded at pause time is the
    // only one we know the reader was actually listening to.
    const item = () => saved?.item ?? currentItemRef.current ?? resumeItemRef.current;

    // The resource was released while it sat paused, so the playhead of that
    // file is gone and asking it to seek is a request the browser may quietly
    // ignore. Fetch a file that *starts* at the paragraph instead; there is no
    // seek to lose.
    if (dropped && saved && item() != null) {
      playFromRef.current?.(item() as number);
      return;
    }

    // A long pause lets the browser drop the resource, and the element comes
    // back with `currentTime` at 0 — so "tiếp tục" restarted the chapter from
    // its first second while the card followed along. Put the playhead back on
    // the same source before play() runs.
    const restore = () => {
      if (!saved || saved.time < 1) return;
      if (audio.currentTime >= saved.time - 1) return;
      const src = audio.currentSrc || audio.src;
      if (!src || (saved.src && src !== saved.src)) return;
      try {
        audio.currentTime = saved.time;
      } catch {
        // not seekable yet (metadata still loading) — the check below repairs it
      }
    };
    if (audio.readyState >= 1) restore();
    else audio.addEventListener("loadedmetadata", restore, { once: true });
    const token = tokenRef.current;
    void audio.play().then(() => {
      // The seek is not reported as successful or refused, so it is verified:
      // desktop keeps the playhead, a phone may have restarted the file under
      // us (that is the "reads the chapter from the top again" report).
      if (!saved || saved.time < 1) return;
      watchRestarted(
        audio,
        saved.time,
        () => tokenRef.current === token && audioRef.current === audio,
        () => {
          const at = item();
          if (at != null) playFromRef.current?.(at);
        },
      );
    }).catch((err: unknown) => {
      setError(err instanceof Error ? err.message : "Không phát được audio.");
      setState("paused");
    });
  }, []);

  const {
    bundleRef,
    loadBundle,
    playBundle,
    playBlob,
    forgetBundle,
  } = useChapterBundle({
    path,
    audioRef,
    tokenRef,
    rateRef,
    voiceRef,
    blocksRef,
    frameRef,
    autoScrollRef,
    pausedRef,
    stateRef,
    debugRef,
    playResolveRef,
    setCurrentItem,
    setState,
    setDebugText,
  });

  const playFrom = useCallback(async (start: number) => {
    const chapterNow = chapter ?? 1;
    const itemsNow = itemsRef.current;
    const first = Math.max(0, start);
    if (first >= itemsNow.length) return;
    const token = tokenRef.current + 1;
    tokenRef.current = token;
    pausedRef.current = false;
    setError("");
    setState("loading");
    try {
      let index = paragraphAt(first);
      if (index == null) {
        // A selection in a trailing block (a quote or a footnote after the last
        // paragraph) matched no paragraph, and `index ?? 0` then started the
        // whole chapter from the top. Walk back to the nearest paragraph; if
        // there is none, stay silent like the sentence path always did.
        for (let back = Math.min(first, itemsNow.length - 1); back >= 0; back -= 1) {
          const item = itemsNow[back];
          if (item?.type === "p" && item.text?.trim()) {
            index = back;
            break;
          }
        }
      }
      if (index == null) return;

      // Prefer the chapter's cached bundle: one continuous source that keeps
      // playing while the screen is off (see playBundle). A cold chapter, a
      // chapter rendered by an older voice or a decode error all resolve
      // "failed" and drop through to the sentence stream below.
      const meta = await loadBundle(chapterNow, voiceRef.current, index);
      if (token !== tokenRef.current) return;
      // A bundle only answers for the paragraph it was asked from. When its
      // first item sits *after* the requested one, the cache does not hold that
      // paragraph: the pre-render stopped short of the chapter's end, or the
      // paragraph was never rendered. Both this path and the server then clamp
      // to the nearest cached paragraph, and past the end that is the chapter's
      // last one — pressing "Đoạn sau" threw the card to the bottom of the
      // chapter and replayed the last paragraph. The sentence stream plays
      // exactly the paragraph that was asked for, and writes it through, so the
      // next attempt finds a bundle.
      const covered = Boolean(meta && meta.items.length > 0 && meta.items[0].i === index);
      if (meta && !covered) {
        forgetBundle();
      }
      if (!meta) {
        // A 409 is often transient (the pre-render is still filling this
        // chapter, or the voice was not known yet): forget it, so the next
        // press tries the bundle again instead of streaming forever.
        forgetBundle();
      }
      if (meta && covered) {
        setCurrentItem(index);
        const result = await playBundle(chapterNow, meta, index, token);
        if (token !== tokenRef.current) return;
        if (result === "ended") {
          setState("idle");
          setCurrentItem(null);
          clearLook();
          onEndRef.current?.();
          return;
        }
      }

      while (index != null) {
        if (token !== tokenRef.current) return;
        const element = blocksRef.current.byItem.get(index) || null;
        setCurrentItem(index);
        highlightParagraph(frameRef.current?.contentDocument, element, autoScrollRef.current);
        setState("playing");
        // Buffer the paragraphs after this one while this one plays, so the
        // next paragraph starts instantly instead of "read → then load".
        primeCache(index + 1);

        for await (const chunk of paragraphAudio(index)) {
          if (token !== tokenRef.current) return;
          const url = URL.createObjectURL(chunk.wav);
          try {
            await playBlob(url, [[chunk.header.s, chunk.header.e, 0]], element, index);
          } finally {
            URL.revokeObjectURL(url);
          }
        }

        index = paragraphAt(index + 1);
      }

      // The loop can fall out *after* stop() was called (the last audio ended
      // as the reader turned the page). Reporting the end then makes the page
      // advance one more chapter, so a manual "next chapter" ended up two
      // chapters ahead: only a session that is still the current one ends.
      if (token !== tokenRef.current) return;
      setState("idle");
      setCurrentItem(null);
      clearLook();
      onEndRef.current?.();
    } catch (err) {
      if (token !== tokenRef.current) return;
      setError(err instanceof Error ? err.message : "Không phát được audio.");
      setState("idle");
    }
  }, [blocksRef, chapter, clearLook, frameRef, forgetBundle, loadBundle, paragraphAt,
      paragraphAudio, playBlob, playBundle, primeCache, setCurrentItem]);

  const play = useCallback(() => {
    if (state === "paused") {
      resume();
      return;
    }
    // Not paused, but a session may have been torn down while it *was* paused
    // (the OS/media-session "stop" action, a sync jump, a panel change). The
    // card is still on the paragraph being read, so start again from there —
    // the reader pressed "play", not "read the chapter from the top".
    const current = currentItemRef.current ?? resumeItemRef.current;
    void playFrom(current == null ? 0 : current);
  }, [playFrom, resume, state]);

  const toggle = useCallback(() => {
    if (state === "playing") pause();
    else if (state === "paused") resume();
    else play();
  }, [pause, play, resume, state]);

  const seek = useCallback((direction: -1 | 1) => {
    const itemsNow = itemsRef.current;
    let target = currentItemRef.current;
    if (target == null) target = direction > 0 ? -1 : itemsNow.length;
    for (target += direction; target >= 0 && target < itemsNow.length; target += direction) {
      const item = itemsNow[target];
      if (item.type === "p" && item.text?.trim()) {
        stop();
        void playFrom(target);
        return;
      }
    }
  }, [playFrom, stop]);

  const test = useCallback(async () => {
    if (testing) return;
    setTesting(true);
    setError("");
    let audio: HTMLAudioElement | null = null;
    let url = "";
    try {
      const selected = status?.voices?.find((item) => item.id === voiceRef.current);
      const name = selected?.label || selected?.id || "tiếng Việt";
      const result = await synthesizeTts(`Xin chào, đây là giọng đọc ${name}.`, voiceRef.current || null);
      url = URL.createObjectURL(result.blob);
      audio = new Audio(url);
      testAudioRef.current = audio;
      audio.playbackRate = rateRef.current;
      audio.preservesPitch = true;
      await new Promise<void>((resolve, reject) => {
        audio!.onended = () => resolve();
        audio!.onerror = () => reject(new Error("Không phát được audio nghe thử."));
        void audio!.play().catch(reject);
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Nghe thử thất bại.");
    } finally {
      audio?.pause();
      if (url) URL.revokeObjectURL(url);
      if (testAudioRef.current === audio) testAudioRef.current = null;
      setTesting(false);
    }
  }, [status?.voices, testing]);

  const setVoice = useCallback((next: string) => {
    setVoiceState(next);
    try { localStorage.setItem(VOICE_KEY, next); } catch { /* ignore */ }
    stop();
  }, [stop]);

  const setRate = useCallback((next: number) => {
    const clamped = Math.min(2, Math.max(0.6, next));
    setRateState(clamped);
    try { localStorage.setItem(RATE_KEY, String(clamped)); } catch { /* ignore */ }
    if (audioRef.current) {
      audioRef.current.defaultPlaybackRate = clamped;
      audioRef.current.playbackRate = clamped;
    }
  }, []);

  pauseRef.current = pause;
  resumeRef.current = resume;
  stopRef.current = stop;
  seekRef.current = seek;
  playFromRef.current = (index: number) => void playFrom(index);
  useMediaSession({
    state,
    chapter,
    bookTitle,
    author,
    audioRef,
    pausedRef,
    stateRef,
    pauseRef,
    resumeRef,
    stopRef,
    seekRef,
    nextChapterRef,
    prevChapterRef,
  });
  useEffect(() => () => { stop(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return {
    state,
    error,
    debugText,
    currentItem,
    resumeItem,
    voice,
    setVoice,
    rate,
    setRate,
    voices,
    status,
    statusQuery,
    play,
    pause,
    resume,
    toggle,
    stop,
    seek,
    test,
    testing,
    speakFrom: (index: number) => void playFrom(index),
  };
}
