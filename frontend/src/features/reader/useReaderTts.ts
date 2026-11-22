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
import { claimMediaOwner, registerMediaSource, setMediaOwnerPlaybackState } from "../mediaController.mjs";
import {
  clearMarks,
  highlightParagraph,
  highlightSentence,
  type BlockMap,
  type ReaderItem,
} from "./readerDom";

type TtsState = "idle" | "loading" | "playing" | "paused";

/** One synthesized sentence as delivered by /api/tts/stream. */
type TtsChunk = { header: { s: number; e: number }; wav: Blob };

const VOICE_KEY = "v2.tts.voice";
const RATE_KEY = "v2.tts.rate";

// `?ttsdebug=1` turns on a one-line readout of what the player believes, so a
// report of "the highlight runs ahead of the voice" can be answered with
// numbers instead of guesses. Off by default and no cost when off: the state
// is only written inside timeupdate, and only when the flag is set.
const DEBUG = (() => {
  try {
    return new URLSearchParams(window.location.search).has("ttsdebug");
  } catch {
    return false;
  }
})();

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
  const pausedAtRef = useRef<{ src: string; time: number } | null>(null);
  // The media resource was released while it sat paused (`emptied`): the saved
  // playhead means nothing any more, the element will start at 0.
  const droppedRef = useRef(false);
  // `resume` is declared above `playFrom`, so it reaches it through a ref set
  // once the callback exists.
  const playFromRef = useRef<((index: number) => void) | null>(null);
  const playResolveRef = useRef<(() => void) | null>(null);
  const onEndRef = useRef<(() => void) | undefined>(onEnd);
  // Frontend audio buffer: WAV chunks per paragraph so /api/tts/stream is
  // fetched a few paragraphs ahead instead of "read → then load".
  const chunkCacheRef = useRef(new Map<number, { voice: string; chunks: TtsChunk[] }>());
  const inflightRef = useRef(new Map<number, Promise<TtsChunk[]>>());
  const fetchAbortRef = useRef<AbortController | null>(null);
  // Bumped on chapter change so an in-flight fetch from the previous chapter
  // never writes its chunks into the fresh buffer (indices collide).
  const cacheEpochRef = useRef(0);
  // Paragraph timing of the whole cached chapter, keyed by chapter+voice. A
  // cold chapter answers 409 and stays `null` until the next attempt.
  const bundleRef = useRef<{ key: string; meta: ChapterAudioMeta | null }>({ key: "", meta: null });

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
  useEffect(() => {
    cacheEpochRef.current += 1;
    fetchAbortRef.current?.abort();
    fetchAbortRef.current = null;
    chunkCacheRef.current.clear();
    inflightRef.current.clear();
  }, [chapter]);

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
    tokenRef.current += 1;
    fetchAbortRef.current?.abort();
    fetchAbortRef.current = null;
    inflightRef.current.clear();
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
  }, [clearLook, setCurrentItem]);

  const pause = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || state !== "playing") return;
    pausedRef.current = true;
    droppedRef.current = false;
    pausedAtRef.current = { src: audio.currentSrc || audio.src, time: audio.currentTime };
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
    const item = () => currentItemRef.current ?? resumeItemRef.current;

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

  const paragraphAt = useCallback((from: number) => {
    const itemsNow = itemsRef.current;
    for (let index = Math.max(0, from); index < itemsNow.length; index += 1) {
      if (itemsNow[index].type === "p" && itemsNow[index].text?.trim()) return index;
    }
    return null;
  }, []);

  // Buffered audio per paragraph index: [voiceKey, chunks]. /api/tts/stream
  // only emits once the backend synthesizes a sentence, so without a frontend
  // buffer playback stalled at paragraph starts ("read then load"). The cache
  // is primed a few paragraphs ahead and never re-requests a warm entry.

  /** Fetch one paragraph into the buffer (deduped; aborted by stop()). */
  const fetchParagraph = useCallback((index: number): Promise<TtsChunk[]> => {
    const text = itemsRef.current[index]?.text?.trim();
    if (!text) return Promise.resolve([]);
    const voiceNow = voiceRef.current;
    const cached = chunkCacheRef.current.get(index);
    if (cached && cached.voice === voiceNow) return Promise.resolve(cached.chunks);
    const existing = inflightRef.current.get(index);
    if (existing) return existing;
    const controller = fetchAbortRef.current || new AbortController();
    fetchAbortRef.current = controller;
    const epoch = cacheEpochRef.current;
    const task = (async () => {
      const chunks: TtsChunk[] = [];
      const stream = synthesizeTtsStream(text, voiceNow || null, controller.signal);
      for await (const part of stream) {
        chunks.push({ header: { s: part.header.s, e: part.header.e }, wav: part.wav });
      }
      if (cacheEpochRef.current === epoch) {
        chunkCacheRef.current.set(index, { voice: voiceNow, chunks });
      }
      return chunks;
    })();
    inflightRef.current.set(index, task);
    task.catch(() => undefined).finally(() => {
      if (inflightRef.current.get(index) === task) inflightRef.current.delete(index);
    });
    return task;
  }, []);

  /** Warm the buffer for the next few paragraphs so playback never waits on the
   *  network, and drop audio that fell too far behind to bound memory. */
  const primeCache = useCallback((center: number) => {
    let cursor = paragraphAt(center);
    for (let count = 0; cursor != null && count <= PREFETCH_AHEAD; count += 1) {
      void fetchParagraph(cursor).catch(() => undefined);
      cursor = paragraphAt(cursor + 1);
    }
    for (const key of Array.from(chunkCacheRef.current.keys())) {
      if (key < center - 3) chunkCacheRef.current.delete(key);
    }
  }, [fetchParagraph, paragraphAt]);

  /** Audio of one paragraph: replayed from the buffer when warm, otherwise
   *  streamed sentence-by-sentence (fast first sound) while filling the buffer
   *  so the next pass is gapless. */
  const paragraphAudio = useCallback((index: number): AsyncGenerator<TtsChunk> => {
    const voiceNow = voiceRef.current;
    const text = itemsRef.current[index]?.text?.trim();
    const cached = chunkCacheRef.current.get(index);
    const inflight = inflightRef.current.get(index);
    const controller = fetchAbortRef.current || new AbortController();
    fetchAbortRef.current = controller;
    const epoch = cacheEpochRef.current;
    return (async function* () {
      if (!text) return;
      if (cached && cached.voice === voiceNow) {
        for (const chunk of cached.chunks) yield chunk;
        return;
      }
      if (inflight) {
        for (const chunk of await inflight) yield chunk;
        return;
      }
      const chunks: TtsChunk[] = [];
      const stream = synthesizeTtsStream(text, voiceNow || null, controller.signal);
      for await (const part of stream) {
        const chunk = { header: { s: part.header.s, e: part.header.e }, wav: part.wav };
        chunks.push(chunk);
        yield chunk;
      }
      if (cacheEpochRef.current === epoch) {
        chunkCacheRef.current.set(index, { voice: voiceNow, chunks });
      }
    })();
  }, []);

  const playBlob = useCallback(
    (url: string, segs: number[][], element: HTMLElement | null, itemIndex: number) =>
      new Promise<void>((resolve, reject) => {
        const audio = audioRef.current;
        if (!audio) {
          reject(new Error("audio element unavailable"));
          return;
        }
        const frameDoc = frameRef.current?.contentDocument || null;
        let lastSeg = -1;
        const onTime = () => {
          if (!segs.length) return;
          const now = audio.currentTime;
          let active = 0;
          for (let index = 0; index < segs.length; index += 1) {
            if (segs[index][2] <= now + 0.03) active = index;
            else break;
          }
          if (active === lastSeg) return;
          lastSeg = active;
          const seg = segs[active];
          if (seg) highlightSentence(frameDoc, element, seg[0], seg[1]);
        };
        const finish = () => {
          audio.removeEventListener("timeupdate", onTime);
          audio.removeEventListener("ended", finish);
          audio.removeEventListener("error", fail);
          if (playResolveRef.current === finish) playResolveRef.current = null;
          resolve();
        };
        const fail = () => {
          audio.removeEventListener("timeupdate", onTime);
          audio.removeEventListener("ended", finish);
          audio.removeEventListener("error", fail);
          if (playResolveRef.current === fail) playResolveRef.current = null;
          reject(new Error("Không phát được đoạn TTS."));
        };
        audio.src = url;
        audio.playbackRate = rateRef.current;
        audio.preservesPitch = true;
        audio.addEventListener("timeupdate", onTime);
        audio.addEventListener("ended", finish);
        audio.addEventListener("error", fail);
        playResolveRef.current = finish;
        setCurrentItem(itemIndex);
        if (!pausedRef.current) {
          void audio.play().catch(fail);
        }
      }),
    [frameRef, setCurrentItem],
  );

  /**
   * The chapter's paragraph timing, or null when it has no warm bundle.
   *
   * `from` is part of the key because it selects a different virtual file: the
   * server serves the chapter *starting* at that item, so the timing is rebased
   * and the audio really begins there instead of relying on a seek.
   */
  const loadBundle = useCallback(async (
    chapterNow: number,
    voiceNow: string,
    from = 0,
  ) => {
    if (!path) return null;
    const key = `${chapterNow}|${voiceNow}|${from}`;
    if (bundleRef.current.key === key) return bundleRef.current.meta;
    const meta = await getChapterAudioMeta(path, chapterNow, voiceNow || null, from)
      .catch(() => null);
    bundleRef.current = { key, meta };
    return meta;
  }, [path]);

  /**
   * Play the whole cached chapter from one `<audio src>`, seeking the reader to
   * `fromIndex`.
   *
   * This is the path that survives the screen going off: one continuous MP3
   * keeps the media element "audible", which is what stops Chrome from freezing
   * the page after a few minutes hidden. The sentence-per-blob path pauses and
   * re-points the element between sentences, and the freeze lands in one of
   * those gaps.
   *
   * Resolves "ended" when the chapter finished, "failed" when it could not
   * start (no bundle, decode error) — the caller then streams as before.
   */
  const playBundle = useCallback(
    (chapterNow: number, meta: ChapterAudioMeta, fromIndex: number, token: number) =>
      new Promise<"ended" | "failed">((resolve) => {
        const audio = audioRef.current;
        if (!audio || !meta.items.length) {
          resolve("failed");
          return;
        }
        const items = meta.items;
        // Clamp instead of falling back to the first paragraph: a clicked
        // paragraph that the bundle does not contain (silence-only line, a
        // paragraph rendered earlier under another index) must start at the
        // nearest cached one after it, never at the top of the chapter.
        const first = items.find((item) => item.i >= fromIndex) || items[items.length - 1];
        const sr = meta.sr || 1;
        // How long is this file, really?
        //
        // `audio.duration` is the best answer when it is plausible, and a
        // trap when it is not: a media element reports a *guess* for an MP3
        // (derived from the first frame's bitrate and the byte count), it grows
        // while a progressive stream is still downloading, and a bundle is a
        // concatenation of many small MP3s, so the guess can be off by orders
        // of magnitude. Dividing by such a value walked a whole chapter in
        // about three seconds and parked the highlight on the last paragraph
        // while the voice kept reading. The manifest's sample estimate is
        // never off by more than ~15% on real chapters, so anything outside a
        // generous band around it is discarded: then progress is measured in
        // manifest seconds, which lag slightly instead of racing.
        const total = () => {
          const real = audio.duration;
          const estimate = meta.total || 0;
          if (!Number.isFinite(real) || real <= 0) return estimate;
          if (estimate > 0) {
            const ratio = real / estimate;
            if (ratio < 0.6 || ratio > 1.6) return estimate;
          }
          return real;
        };
        const scale = () => {
          const now = total();
          return now > 0 && meta.total > 0 ? now / meta.total : 1;
        };
        // Two independent answers to "which paragraph is this?":
        //
        //   * bytes: a paragraph's audio is exactly its MP3, so its share of the
        //     file's bytes is exact. This is what stopped the card running ahead
        //     of the voice and halting before the end of the chapter.
        //   * seconds: `currentTime` against the manifest's sample timeline,
        //     with the element's own duration trusted only inside a plausible
        //     band (see `total`).
        //
        // Either can be wrong for a moment (a stale manifest row, a duration
        // the browser re-estimates mid-stream) and a wrong one either races or
        // lands on the last paragraph. Taking the *earlier* answer means a bad
        // number can only hold the card back briefly, never teleport it — which
        // is what "the highlight sometimes jumps straight to the bottom" was.
        // Byte offsets must *increase* with every paragraph (an empty one is
        // dropped server-side). A table where they are all zero still "looks"
        // like a valid table and every position then resolves to the last
        // paragraph — the card jumps to the bottom of the chapter at once.
        const increasing = items.every((item, index) => index === 0 ||
          (item.bstart || 0) > (items[index - 1].bstart || 0));
        // `exact` means the server counted MP3 frames, so `start`/`dur` are the
        // playing time itself: no estimate, no clamp, no drift. Bytes stay the
        // fallback for an older response.
        const exact = meta.exact === true;
        const byteTotal = meta.items.reduce((sum, item) => sum + (item.blen || 0), 0);
        const byBytes = !exact && meta.items.length > 0 &&
          meta.items.every((item) => typeof item.bstart === "number" && (item.blen || 0) > 0) &&
          (meta.bytes || 0) > 0 &&
          // The table has to describe the file that is being served: a response
          // built from a different, older manifest is worse than no byte table.
          Math.abs(byteTotal - (meta.bytes || 0)) <= 1 &&
          increasing;
        const byteBoundary = (item: (typeof items)[number]) => item.bstart || 0;
        const timeBoundary = (item: (typeof items)[number]) => item.start || 0;

        const indexAt = (value: number, field: (item: (typeof items)[number]) => number) => {
          let low = 0;
          let high = items.length - 1;
          let found = 0;
          while (low <= high) {
            const mid = (low + high) >> 1;
            if (field(items[mid]) <= value) {
              found = mid;
              low = mid + 1;
            } else {
              high = mid - 1;
            }
          }
          return found;
        };

        const bytePosition = () => {
          const size = total();
          if (!byBytes || !(size > 0)) return Number.POSITIVE_INFINITY;
          return Math.min(1, audio.currentTime / size) * (meta.bytes || 0);
        };
        const secondPosition = () => {
          if (exact) return Math.min(audio.currentTime, meta.total || audio.currentTime);
          const size = total();
          const now = size > 0 ? Math.min(audio.currentTime, size) : audio.currentTime;
          return now / (scale() || 1);
        };

        let lastItem = -1;
        let lastPart = -1;
        let lastIndex = -1;
        const onTime = () => {
          if (token !== tokenRef.current) return;
          const byTime = indexAt(secondPosition(), timeBoundary);
          const byByte = byBytes ? indexAt(bytePosition(), byteBoundary) : byTime;
          // Bytes are exact, so they answer; the timeline is the sanity bound.
          let found = byByte;
          if (byBytes && byByte > byTime + 4) found = byTime;
          if (lastIndex >= 0) {
            // A single continuous source never rewinds, and one `timeupdate`
            // (a few per second) cannot cover more than a paragraph or two.
            // A candidate that is far from both the card and the timeline is a
            // bad number, not playback — which is what "the highlight sometimes
            // jumps straight to the bottom" was. Hold the card and let the next
            // tick, recomputed from currentTime, catch up.
            if (found > lastIndex + 3) {
              found = Math.abs(byTime - lastIndex) <= 3 ? byTime : lastIndex;
            }
            if (found < lastIndex) found = lastIndex;
            if (found > lastIndex + 3) found = lastIndex;
          }
          lastIndex = found;
          const item = items[found];
          if (!item) return;
          if (DEBUG) {
            const now = Date.now();
            if (now - (debugRef.current.at || 0) > 250) {
              debugRef.current.at = now;
              const dur = total();
              const pos = dur > 0 ? Math.min(1, audio.currentTime / dur) : 0;
              setDebugText(
                `from=${first.i} i=${item.i} t=${audio.currentTime.toFixed(1)}/${dur.toFixed(0)}s` +
                ` pos=${(pos * 100).toFixed(1)}% meta=${meta.total}s` +
                ` scale=${scale().toFixed(3)} rate=${audio.playbackRate}` +
                ` byte=${byBytes ? byByte : "-"} time=${byTime} st=${stateRef.current}`,
              );
            }
          }
          const element = blocksRef.current.byItem.get(item.i) || null;
          if (item.i !== lastItem) {
            lastItem = item.i;
            lastPart = -1;
            setCurrentItem(item.i);
            highlightParagraph(
              frameRef.current?.contentDocument,
              element,
              autoScrollRef.current && document.visibilityState === "visible",
            );
          }
          // Sentence highlight: split the paragraph by the same measure that
          // placed the card (bytes when they are usable, sample seconds
          // otherwise), in proportion to each sentence's share of the item.
          const word = byBytes
            ? (Math.max(0, bytePosition() - (item.bstart || 0)) / ((item.blen || 0) || 1))
            : (Math.max(0, secondPosition() - item.start) / (item.dur || 1));
          const totalSamples = item.parts.reduce((sum, p) => sum + (p[2] || 0), 0) || 1;
          let clock = 0;
          let part = item.parts.length - 1;
          for (let index = 0; index < item.parts.length; index += 1) {
            const share = (item.parts[index][2] || 0) / totalSamples;
            if (word < clock + share) {
              part = index;
              break;
            }
            clock += share;
          }
          if (part !== lastPart) {
            lastPart = part;
            const span = item.parts[part];
            if (span) highlightSentence(frameRef.current?.contentDocument, element, span[0], span[1]);
          }
        };
        // `timeupdate` only fires a few times per second, so a card that waits
        // for it lands up to a quarter of a second after the voice. While the
        // page is visible the position is sampled every frame instead; the
        // event stays as the ticker for a hidden page, where the browser stops
        // animation frames entirely (see docs/read-aloud-background.md).
        let frame = 0;
        const pump = () => {
          onTime();
          frame = requestAnimationFrame(pump);
        };
        const startPump = () => {
          if (!frame && document.visibilityState === "visible") frame = requestAnimationFrame(pump);
        };
        const stopPump = () => {
          if (frame) cancelAnimationFrame(frame);
          frame = 0;
        };
        const onVisibility = () => {
          if (document.visibilityState === "visible") startPump();
          else stopPump();
        };
        document.addEventListener("visibilitychange", onVisibility);
        const cleanup = () => {
          stopPump();
          document.removeEventListener("visibilitychange", onVisibility);
          audio.removeEventListener("timeupdate", onTime);
          audio.removeEventListener("ended", onEnded);
          audio.removeEventListener("error", onError);
          if (playResolveRef.current === interrupted) playResolveRef.current = null;
        };
        const onEnded = () => {
          cleanup();
          resolve("ended");
        };
        const onError = () => {
          cleanup();
          resolve("failed");
        };
        // `stop()` resolves this to unwind a pending play — it must not look
        // like the chapter finished, or every stop would advance the chapter.
        const interrupted = () => {
          cleanup();
          resolve("failed");
        };
        // Drop the previous source first: a leftover `readyState` used to make
        // an "already loaded" shortcut fire against the old media.
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
        audio.addEventListener("timeupdate", onTime);
        audio.addEventListener("ended", onEnded);
        audio.addEventListener("error", onError);
        playResolveRef.current = interrupted;
        audio.preservesPitch = true;
        const begin = () => {
          if (token !== tokenRef.current) {
            cleanup();
            resolve("failed");
            return;
          }
          // Assigning `src` resets playbackRate to defaultPlaybackRate, so the
          // rate the reader chose is applied again here — otherwise every
          // bundled chapter played at 1× whatever the setting said.
          audio.playbackRate = rateRef.current;
          startPump();
          setState("playing");
          setCurrentItem(first.i);
          highlightParagraph(
            frameRef.current?.contentDocument,
            blocksRef.current.byItem.get(first.i) || null,
            autoScrollRef.current && document.visibilityState === "visible",
          );
          void audio.play().catch(() => {
            cleanup();
            resolve("failed");
          });
        };
        audio.addEventListener("loadedmetadata", begin, { once: true });
        // The file *starts* at the requested paragraph (`from`), so there is no
        // seek to lose: the reader asked the server for a slice, not for a jump
        // inside the whole chapter.
        audio.src = chapterAudioUrl(path, chapterNow, voiceRef.current || null, first.i);
      }),
    [blocksRef, frameRef, path, setCurrentItem],
  );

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
        bundleRef.current = { key: "", meta: null };
      }
      if (!meta) {
        // A 409 is often transient (the pre-render is still filling this
        // chapter, or the voice was not known yet): forget it, so the next
        // press tries the bundle again instead of streaming forever.
        bundleRef.current = { key: "", meta: null };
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
  }, [blocksRef, chapter, clearLook, frameRef, loadBundle, paragraphAt, paragraphAudio,
      playBlob, playBundle, primeCache, setCurrentItem]);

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
  useEffect(() => registerMediaSource("tts", {
    isPlaying: () => stateRef.current === "playing",
    pause: () => pauseRef.current(),
    resume: () => resumeRef.current(),
  }), []);

  // Lock-screen / hardware keys follow the same rule as the notification: the
  // reader owns the media session while a reading session exists (playing,
  // loading or paused) and hands it back when it goes idle, so the background
  // music gets its own metadata and next/previous back.
  const active = state !== "idle";
  useEffect(() => {
    if (!active || chapter == null) return;
    const book = bookTitle || "Translate Book";
    return claimMediaOwner("tts", {
      // "12. <tên sách>" reads the same in both locales and needs no dictionary
      // entry: the notification is chrome, not page copy.
      metadata: { title: `${chapter}. ${book}`, artist: author || book, album: "Translate Book" },
      next: () => nextChapterRef.current?.(),
      prev: () => prevChapterRef.current?.(),
      seekForward: () => seekRef.current(1),
      seekBackward: () => seekRef.current(-1),
      stop: () => stopRef.current(),
      playbackState: state === "playing" ? "playing" : "paused",
    });
  }, [active, chapter, bookTitle, author]);

  // Play/pause must not re-claim the session: only the state of the same owner
  // changes, so the notification keeps its metadata instead of blinking.
  useEffect(() => {
    if (!active) return;
    setMediaOwnerPlaybackState("tts", state === "playing" ? "playing" : "paused");
  }, [active, state]);

  // Freeze watchdog. A hidden page may be frozen by the browser; when it thaws
  // (or on the first event after the screen comes back) the media element is
  // sitting paused while the session still says "playing". Nothing else would
  // restart it, and the user heard silence since the freeze.
  useEffect(() => {
    const wake = () => {
      const audio = audioRef.current;
      if (!audio || pausedRef.current || stateRef.current !== "playing") return;
      if (!audio.paused) return;
      void audio.play().catch(() => undefined);
    };
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("pageshow", wake);
    window.addEventListener("focus", wake);
    return () => {
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("pageshow", wake);
      window.removeEventListener("focus", wake);
    };
  }, []);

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
