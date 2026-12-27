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
import { ensureChapterSource, paragraphIndexFor } from "./audio/chapterSource";
import { nativeSetRate, nativeStop, pauseNativeAt, resumeNative } from "./audio/nativeAudio";
import { watchRestarted } from "./audio/resumeSeek";
import { useChapterBundle } from "./audio/useChapterBundle";
import { useMediaSession } from "./audio/useMediaSession";
import { useParagraphAudio } from "./audio/useParagraphAudio";
import { useServiceAdopt } from "./audio/useServiceAdopt";
import { useVoicePreview } from "./audio/useVoicePreview";
import { RATE_KEY, VOICE_KEY, storedRate, storedVoice } from "./audio/ttsPrefs";

import type { TtsState } from "./audio/ttsTypes";

/** Paragraphs buffered around the playing one so playback never waits on the
 *  network mid-chapter (the whole point of preloading the stream). */
const PREFETCH_AHEAD = 3;

export function useReaderTts({
  path = "",
  chapter,
  total = null,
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
  /** Chapter count of the open book, so a refilled queue stops at the end. */
  total?: number | null;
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
  /** "Đang tạo audio…" — shown while the server renders a chapter. */
  const [notice, setNotice] = useState("");
  const [currentItem, setCurrentItemState] = useState<number | null>(null);
  /** Sentence inside the current paragraph (see `partSeconds`): the reading
   *  position is saved at this granularity, so "tiếp tục" starts on the line
   *  the voice stopped at, not on the paragraph's first word. */
  const [currentPart, setCurrentPartState] = useState(0);
  // Where a fresh "play" picks up after the session was torn down: the chapter
  // and paragraph the reader last heard. Reset on a chapter change.
  const [resumeItem, setResumeItem] = useState<number | null>(null);
  const [voice, setVoiceState] = useState(storedVoice);
  const [rate, setRateState] = useState(storedRate);
  const [debugText, setDebugText] = useState("");

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const tokenRef = useRef(0);
  const itemsRef = useRef(items);
  const voiceRef = useRef(voice);
  const rateRef = useRef(rate);
  const testAudioRef = useRef<HTMLAudioElement | null>(null);
  const debugRef = useRef<{ at: number }>({ at: 0 });
  const pausedRef = useRef(false);
  const autoScrollRef = useRef(autoScroll);
  const chapterRef = useRef(chapter);
  const currentItemRef = useRef<number | null>(null);
  const currentPartRef = useRef(0);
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

  const setCurrentPart = useCallback((part: number | null) => {
    currentPartRef.current = part ?? 0;
    setCurrentPartState(part ?? 0);
  }, []);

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
    currentPartRef.current = 0;
    setCurrentPartState(0);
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
  const preview = useVoicePreview({ status, voiceRef, rateRef, testAudioRef });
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
    setNotice("");
    stopPainting();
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
    // The screen-off path lives in a foreground service; stopping the reading
    // session has to silence it too, or the voice keeps going with a dead UI.
    nativeStop();
    setState("idle");
    setCurrentItem(null);
    clearLook();
  }, [abortInflight, clearLook, setCurrentItem]);

  const pause = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || state !== "playing") return;
    // Screen-off playback lives in the platform service; pausing it remembers
    // the paragraph so "tiếp tục" resumes there, not at the session's start.
    const rested = pauseNativeAt(currentItemRef.current ?? resumeItemRef.current);
    if (rested) {
      pausedRef.current = true;
      droppedRef.current = false;
      pausedAtRef.current = rested;
      setState("paused");
      return;
    }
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
    if (resumeNative()) {
      // The platform player kept its own position across the pause.
      pausedRef.current = false;
      pausedAtRef.current = null;
      droppedRef.current = false;
      setState("playing");
      return;
    }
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
    setCurrentPart,
    setState,
    setDebugText,
  });

  /** Did the session reach the chapter's last readable paragraph?
   *
   *  The end of an audio source is not proof that the chapter ended: an aborted
   *  or replaced player reports `ended` within a second. One paragraph of slack
   *  covers the card lagging a tick behind the last line. */
  const reachedChapterEnd = useCallback(() => {
    const itemsNow = itemsRef.current;
    const last = paragraphIndexFor(itemsNow, itemsNow.length);
    if (last == null) return true;
    const reached = currentItemRef.current;
    return reached != null && reached >= last - 1;
  }, []);

  const playFrom = useCallback(async (start: number, startPart = 0) => {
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
      let index = paragraphAt(first) ?? paragraphIndexFor(itemsNow, first);
      if (index == null) return;

      // Prefer the chapter's cached bundle: one continuous source that keeps
      // playing while the screen is off (see playBundle). A cold chapter, a
      // chapter rendered by an older voice or a decode error all resolve
      // "failed" and drop through to the sentence stream below.
      // A downloaded pack wins over the server bundle: one 24 kbps file per
      // chapter that plays from the Cache API, with no server in the path.
      // A cached pack or bundle answers now; a chapter with no audio yet is
      // rendered by the server (with a progress line) instead of being streamed
      // sentence by sentence — that path dies with the screen off.
      const source = await ensureChapterSource({
        path,
        chapter: chapterNow,
        voice: voiceRef.current || "",
        index,
        loadBundle,
        onNotice: setNotice,
        cancelled: () => token !== tokenRef.current,
        reload: forgetBundle,
      });
      if (token !== tokenRef.current) return;
      const meta = source?.meta || null;
      // A bundle only answers for the paragraph it was asked from. When its
      // first item sits *after* the requested one, the cache does not hold that
      // paragraph: the pre-render stopped short of the chapter's end, or the
      // paragraph was never rendered. Both this path and the server then clamp
      // to the nearest cached paragraph, and past the end that is the chapter's
      // last one — pressing "Đoạn sau" threw the card to the bottom of the
      // chapter and replayed the last paragraph. The sentence stream plays
      // exactly the paragraph that was asked for, and writes it through, so the
      // next attempt finds a bundle.
      const covered = Boolean(source?.covered);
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
        const bundleStartedAt = Date.now();
        // Only the paragraph the request starts in can be entered mid-sentence:
        // the rest of the chapter plays from its beginning.
        const result = await playBundle(
          chapterNow, meta, index, token, startPart, source?.url,
        );
        if (token !== tokenRef.current) return;
        if (result === "ended") {
          // A source can end *early*: the platform player is replaced (or sent a
          // STOP that lands after this session started) when the reader taps
          // "Đoạn sau" while a chapter is still loading, and the element then
          // reports `ended` a second into a nine-minute chapter. Advancing on
          // that threw the reader a whole chapter ahead, which is what "bấm
          // nhanh thì nhảy sang chương sau" was. Only a session that reached
          // the chapter's last readable paragraph has finished the chapter.
          // A source that ends within seconds of starting did not play the
          // chapter, whatever the paragraph counter says: the platform player
          // was replaced, or the bundle covered a sliver. Advancing on that is
          // exactly "bấm Đoạn sau là nhảy sang chương sau".
          const played = Date.now() - bundleStartedAt > 4000;
          const finished = played && reachedChapterEnd();
          setState("idle");
          setCurrentItem(null);
          clearLook();
          if (finished) onEndRef.current?.();
          else setNotice("Audio dừng giữa chương, bấm Đọc để nghe tiếp.");
          return;
        }
      }

      const firstIndex = index;
      let skipParts = startPart;
      while (index != null) {
        if (token !== tokenRef.current) return;
        const element = blocksRef.current.byItem.get(index) || null;
        setCurrentItem(index);
        setCurrentPart(0);
        highlightParagraph(frameRef.current?.contentDocument, element, autoScrollRef.current);
        setState("playing");
        // Buffer the paragraphs after this one while this one plays, so the
        // next paragraph starts instantly instead of "read → then load".
        primeCache(index + 1);

        let partIndex = 0;
        for await (const chunk of paragraphAudio(index)) {
          if (token !== tokenRef.current) return;
          // Resuming mid-paragraph on the streaming path: this stream is one
          // blob per sentence, so "skip the first N" is the seek.
          if (index === firstIndex && partIndex < skipParts) {
            partIndex += 1;
            continue;
          }
          setCurrentPart(partIndex);
          partIndex += 1;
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
      const finished = reachedChapterEnd();
      setState("idle");
      setCurrentItem(null);
      clearLook();
      if (finished) onEndRef.current?.();
    } catch (err) {
      if (token !== tokenRef.current) return;
      setError(err instanceof Error ? err.message : "Không phát được audio.");
      setState("idle");
    }
  }, [blocksRef, chapter, clearLook, frameRef, forgetBundle, loadBundle, paragraphAt,
      paragraphAudio, playBlob, playBundle, primeCache, reachedChapterEnd, setCurrentItem]);

  // The voice can be a chapter ahead of the text: adopting it moves the text,
  // the card and the highlight under that voice *without* touching the audio.
  const { adopt, stopPainting } = useServiceAdopt({
    chapter, total, path, voiceRef, loadBundle, forgetBundle, setNotice, frameRef,
    blocksRef, autoScrollRef, tokenRef, setState, setCurrentItem, setCurrentPart,
  });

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

  const setVoice = useCallback((next: string) => {
    setVoiceState(next);
    try { localStorage.setItem(VOICE_KEY, next); } catch { /* ignore */ }
    stop();
  }, [stop]);

  const setRate = useCallback((next: number) => {
    const clamped = Math.min(2, Math.max(0.6, next));
    setRateState(clamped);
    try { localStorage.setItem(RATE_KEY, String(clamped)); } catch { /* ignore */ }
    nativeSetRate(clamped);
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
    error: error || preview.error,
    notice,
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
    test: preview.test,
    testing: preview.testing,
    currentPart,
    adopt,
    speakFrom: (index: number, part = 0) => void playFrom(index, part),
    /** Where the next "Đọc" starts, without starting it. */
    setResumePoint: (index: number) => {
      resumeItemRef.current = index;
      setResumeItem(index);
    },
  };
}
