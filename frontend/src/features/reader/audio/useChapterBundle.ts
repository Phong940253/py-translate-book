/**
 * Playing a whole chapter as one continuous source, and the fallback that plays
 * one paragraph as a blob.
 *
 * `playBundle` is the path that survives the screen going off: one MP3 keeps the
 * media element audible, which is what stops Chrome from freezing the page after
 * a few minutes hidden. The sentence-per-blob path pauses and re-points the
 * element between sentences, and the freeze lands in one of those gaps — it is
 * the fallback for a cold chapter, not the default.
 *
 * Which paragraph the voice is on is decided by `lib/ttsTimeline.mjs`; this file
 * owns the element, the events and the card.
 */
import { useCallback, useRef } from "react";
import { chapterAudioUrl, getChapterAudioMeta, type ChapterAudioMeta } from "../../../lib/api";
import { cardIndex, firstItemAt, hasByteTable, itemProgress, partAt, partSeconds, secondPosition, timelineTotal, bytePosition } from "../../../lib/ttsTimeline.mjs";
import { highlightParagraph, highlightSentence, type BlockMap } from "../readerDom";
import { hasNativeAudio, nativeChapterAudio, nativeStop } from "./nativeAudio";
import { planPlayback } from "./playEngine.mjs";
import type { TtsState } from "./ttsTypes";

type DebugRef = { at: number };

// `?ttsdebug=1` turns on a one-line readout of what the player believes, so a
// report of "the highlight runs ahead of the voice" can be answered with numbers
// instead of guesses. Off by default and no cost when off.
const DEBUG = (() => {
  try {
    return new URLSearchParams(window.location.search).has("ttsdebug");
  } catch {
    return false;
  }
})();

export function useChapterBundle({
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
}: {
  path: string;
  audioRef: React.RefObject<HTMLAudioElement | null>;
  tokenRef: React.RefObject<number>;
  rateRef: React.RefObject<number>;
  voiceRef: React.RefObject<string>;
  blocksRef: React.RefObject<BlockMap>;
  frameRef: React.RefObject<HTMLIFrameElement | null>;
  autoScrollRef: React.RefObject<boolean>;
  pausedRef: React.RefObject<boolean>;
  stateRef: React.RefObject<TtsState>;
  debugRef: React.RefObject<DebugRef>;
  playResolveRef: React.RefObject<(() => void) | null>;
  setCurrentItem: (index: number | null) => void;
  setCurrentPart: (part: number | null) => void;
  setState: (state: TtsState) => void;
  setDebugText: (text: string) => void;
}) {
  // Paragraph timing of the whole cached chapter, keyed by chapter+voice. A cold
  // chapter answers 409 and stays `null` until the next attempt.
  const bundleRef = useRef<{ key: string; meta: ChapterAudioMeta | null }>({ key: "", meta: null });

  /* Only the newest playback may paint the highlight.
   *
   * Both players attach a `timeupdate` (or a frame pump) that calls
   * `highlightSentence`, and each one paints *its own* segment. A sentence blob
   * whose promise is abandoned — the loop returned early because the token
   * changed, the element got a new `src` before `ended` could fire — keeps its
   * listener forever: `ended` never arrives for a source that is no longer
   * loaded, so nothing removes it. Two live painters then alternate paragraph
   * A / paragraph B on every tick, which is what "the highlight blinks on and
   * off" looks like on a phone, where the streaming path runs a blob per
   * sentence and leaves more of them behind.
   *
   * So a new playback first disconnects whatever was painting before it.
   */
  const painterRef = useRef<(() => void) | null>(null);
  const takeOverPainting = useCallback((stop: () => void) => {
    painterRef.current?.();
    painterRef.current = stop;
  }, []);

  /** Forget the cached timing so the next press asks the server again. */
  const forgetBundle = useCallback(() => {
    bundleRef.current = { key: "", meta: null };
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
        // The session this blob belongs to. A later press bumps the token and
        // this listener must let go instead of painting into the new session.
        const run = tokenRef.current;
        let lastSeg = -1;
        const onTime = () => {
          // A paused element whose resource was swapped still reports a
          // position; painting it would move the card without the voice.
          if (!segs.length || pausedRef.current) return;
          if (run !== tokenRef.current) {
            detach();
            return;
          }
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
        const detach = () => {
          audio.removeEventListener("timeupdate", onTime);
          audio.removeEventListener("ended", finish);
          audio.removeEventListener("error", fail);
          if (painterRef.current === detach) painterRef.current = null;
        };
        takeOverPainting(detach);
        const finish = () => {
          detach();
          if (playResolveRef.current === finish) playResolveRef.current = null;
          resolve();
        };
        const fail = () => {
          detach();
          if (playResolveRef.current === fail) playResolveRef.current = null;
          reject(new Error("Không phát được đoạn TTS."));
        };
        // One voice, always: a sentence blob is played by the element, so the
        // service must be silent before this element starts — "Đoạn sau" pressed
        // a few times used to leave the chapter playing natively underneath
        // every blob it started.
        nativeStop();
        audio.pause();
        audio.src = url;
        audio.playbackRate = rateRef.current;
        audio.preservesPitch = true;
        audio.addEventListener("timeupdate", onTime);
        audio.addEventListener("ended", finish);
        audio.addEventListener("error", fail);
        playResolveRef.current = finish;
        setCurrentItem(itemIndex);
        if (!pausedRef.current) {
          // Pausing before the sound starts rejects play(); see playBundle.
          void audio.play().catch(() => {
            if (!pausedRef.current) fail();
          });
        }
      }),
    [frameRef, pausedRef, setCurrentItem, takeOverPainting, tokenRef],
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
    const key = `${path}|${chapterNow}|${voiceNow}|${from}`;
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
    (
      chapterNow: number,
      meta: ChapterAudioMeta,
      fromIndex: number,
      token: number,
      startPart = 0,
      /** An offline pack: the whole chapter in one file, so `from` is a seek. */
      src?: string,
    ) =>
      new Promise<"ended" | "failed">((resolve) => {
        // In the app the sound has to come from the platform player: the page is
        // frozen once the screen goes off, and a frozen page cannot load the next
        // chapter. `blob:` URLs (offline packs) cannot be handed to MediaPlayer,
        // so those keep the element.
        // One engine at a time (see playEngine.mjs): switching paths used to
        // leave the other one running — a chapter that fell back to the
        // sentence stream kept playing its blob while the next chapter started
        // natively, and pressing "next" a few times stacked those voices.
        const plan = planPlayback({ hasNative: hasNativeAudio(), src });
        if (plan.stopElement) audioRef.current?.pause();
        if (plan.stopNative) nativeStop();
        const native = plan.engine === "native" ? nativeChapterAudio() : null;
        if (native) {
          native.setMeta({ title: `Chương ${chapterNow}`, subtitle: document.title, chapter: chapterNow });
          native.setPlaybackRate(rateRef.current);
          // A screen-off session has nobody to ask for the next chapter, so the
          // service is handed the next two up front. A cold one is skipped when
          // it fails to load, and the sequence simply stops at the last.
          native.setQueue([1, 2].map((step) => ({
            url: chapterAudioUrl(path, chapterNow + step, voiceRef.current || null),
            chapter: chapterNow + step,
          })));
        }
        const audio = (native ?? audioRef.current) as unknown as HTMLAudioElement;
        if (!audio || !meta.items.length) {
          resolve("failed");
          return;
        }
        const items = meta.items;
        // Clamp instead of falling back to the first paragraph: a clicked
        // paragraph that the bundle does not contain (silence-only line, a
        // paragraph rendered earlier under another index) must start at the
        // nearest cached one after it, never at the top of the chapter.
        const first = firstItemAt(items, fromIndex) || items[items.length - 1];
        // How long is this file, really, and are its byte offsets usable? Both
        // questions have long answers with the rules they encode — they live in
        // `lib/ttsTimeline.ts`, where unit tests can pin them.
        const total = () => timelineTotal(audio.duration, meta.total || 0);
        const scale = () => {
          const now = total();
          return now > 0 && meta.total > 0 ? now / meta.total : 1;
        };
        const byBytes = hasByteTable(meta);
        const secondsNow = () =>
          secondPosition(audio.currentTime, { exact: meta.exact === true, total: meta.total, duration: total() });
        const bytesNow = () => (byBytes
          ? bytePosition(audio.currentTime, total(), meta.bytes || 0)
          : Number.POSITIVE_INFINITY);

        let lastItem = -1;
        let lastPart = -1;
        let lastIndex = -1;
        const onTime = () => {
          if (token !== tokenRef.current) return;
          // Ownership is checked on every tick, not only when the pump starts:
          // a session that lost the highlight (the reader fell back to the
          // sentence-per-blob path, a new press took over) must stop painting
          // *its* idea of the position, or two players move the card back and
          // forth between two paragraphs.
          if (painterRef.current !== cleanup) return;
          // Paused: the element may be sitting on a released resource whose
          // `currentTime` is 0, which would walk the card back to the top of the
          // chapter and make "tiếp tục" resume from there.
          // Paused: the element may be sitting on a released resource whose
          // `currentTime` is 0, which would walk the card back to the top of the
          // chapter and make "tiếp tục" resume from there.
          if (pausedRef.current) return;
          const found = cardIndex({
            items,
            byBytes,
            bytes: bytesNow(),
            seconds: secondsNow(),
            lastIndex,
          });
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
                ` byte=${byBytes ? Math.round(bytesNow()) : "-"} st=${stateRef.current}`,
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
          const word = itemProgress({
            item,
            byBytes,
            bytes: bytesNow(),
            seconds: secondsNow(),
          });
          const part = partAt(item, word);
          if (part !== lastPart) {
            lastPart = part;
            setCurrentPart(part);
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
        // `stopped` and the check before rescheduling: `onTime` can end the
        // session (a state update that stops reading, an error), and the old
        // loop scheduled its next frame *after* that ran, so `stopPump` had
        // already cancelled a stale id and the chain survived the session —
        // a zombie pump that kept painting at the old position.
        let stopped = false;
        const pump = () => {
          frame = 0;
          if (stopped || token !== tokenRef.current) return;
          onTime();
          if (stopped || token !== tokenRef.current) return;
          frame = requestAnimationFrame(pump);
        };
        const startPump = () => {
          if (stopped || frame || document.visibilityState !== "visible") return;
          frame = requestAnimationFrame(pump);
        };
        const stopPump = () => {
          stopped = true;
          if (frame) cancelAnimationFrame(frame);
          frame = 0;
        };
        const onVisibility = () => {
          // Pausing the pump for a hidden page must not kill the session: the
          // reader keeps listening with the screen off and the card has to be
          // right when it comes back.
          if (document.visibilityState === "visible") {
            stopped = false;
            startPump();
          } else if (frame) {
            cancelAnimationFrame(frame);
            frame = 0;
          }
        };
        document.addEventListener("visibilitychange", onVisibility);
        const cleanup = () => {
          stopPump();
          document.removeEventListener("visibilitychange", onVisibility);
          audio.removeEventListener("timeupdate", onTime);
          audio.removeEventListener("ended", onEnded);
          audio.removeEventListener("error", onError);
          if (playResolveRef.current === interrupted) playResolveRef.current = null;
          if (painterRef.current === cleanup) painterRef.current = null;
        };
        takeOverPainting(cleanup);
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
          // Resuming mid-paragraph: the reader stopped in the middle of a
          // sentence. `start`/`dur` are frame-counted when the server says
          // `exact`, so the seek lands on the sentence the voice stopped at
          // instead of replaying the paragraph from its first word.
          // Two sources of offset, one seek: a resumed sentence (`startPart`)
          // and — for an offline pack, which holds the *whole* chapter — the
          // paragraph the reader asked for. The server-path file starts at the
          // requested paragraph, so `first.start` is 0 there and only the part
          // offset applies.
          const into = startPart > 0 ? partSeconds(first, startPart) : 0;
          const seekTo = first.start + into;
          if (seekTo > 0.05) {
            try {
              audio.currentTime = seekTo;
            } catch {
              // metadata refused the seek; the paragraph still plays whole
            }
          }
          void audio.play().catch(() => {
            // A pause pressed before the sound starts rejects this promise too.
            // Taken for a broken file, it sent a paused reader to the sentence
            // stream, which ran on through the chapter and into the next one.
            if (pausedRef.current && token === tokenRef.current) return;
            cleanup();
            resolve("failed");
          });
        };
        audio.addEventListener("loadedmetadata", begin, { once: true });
        // The file *starts* at the requested paragraph (`from`), so there is no
        // seek to lose: the reader asked the server for a slice, not for a jump
        // inside the whole chapter.
        const wanted = src || chapterAudioUrl(path, chapterNow, voiceRef.current || null, first.i);
        if (native) {
          native.source = wanted;
        } else {
          audio.src = wanted;
        }
      }),
    [blocksRef, frameRef, path, setCurrentItem, setCurrentPart, takeOverPainting],
  );

  return { bundleRef, loadBundle, playBundle, playBlob, forgetBundle };
}
