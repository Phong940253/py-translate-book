/**
 * The one document-wide `navigator.mediaSession`.
 *
 * A read-aloud session owns the lock screen while it exists (playing, loading or
 * paused) and hands it back when it goes idle, so the background music gets its
 * own metadata and next/previous keys. Everything goes through
 * `mediaController.mjs` — overwriting `mediaSession.metadata` here would make the
 * notification blink every play/pause and fight the music player.
 *
 * The freeze watchdog also lives here: a hidden page can be frozen by the
 * browser, and on thaw the element sits paused while the session still claims
 * "playing". Nothing else would restart it, and the reader heard silence.
 */
import { useEffect } from "react";
import { claimMediaOwner, registerMediaSource, setMediaOwnerPlaybackState } from "../../mediaController.mjs";
import type { TtsState } from "./ttsTypes";

export function useMediaSession({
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
}: {
  state: TtsState;
  chapter: number | null;
  bookTitle: string;
  author: string | null;
  audioRef: React.RefObject<HTMLAudioElement | null>;
  pausedRef: React.RefObject<boolean>;
  stateRef: React.RefObject<TtsState>;
  pauseRef: React.RefObject<() => void>;
  resumeRef: React.RefObject<() => void>;
  stopRef: React.RefObject<() => void>;
  seekRef: React.RefObject<(direction: -1 | 1) => void>;
  nextChapterRef: React.RefObject<(() => void) | undefined>;
  prevChapterRef: React.RefObject<(() => void) | undefined>;
}) {
  // `active` is derived, then the effects below are unchanged from the version
  // that lived inline: the order of the handlers is what the tests pin.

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
}
