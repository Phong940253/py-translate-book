import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router-dom";
import { ListMusic, Pause, Play, Repeat, Repeat1, Shuffle, SkipBack, SkipForward, Volume2 } from "lucide-react";
import { SleepTimerButton } from "./SleepTimerButton";
import { formatDuration, getMusic } from "../../lib/api";
import { cn } from "../../lib/cn";
import { currentTrack, usePlayerStore } from "./playerStore";
import { clampVolume, createPlaybackSession, loadTrackSrc, playbackEndAction, releaseTrackSrc, shouldResetPendingPlayback, trackNeedsCors } from "./audioPlayback.mjs";
import { claimMediaOwner, installMediaToggle, registerMediaSource } from "../mediaController.mjs";
import { createBackgroundAudioRouter } from "./backgroundAudio.mjs";
import { t } from "../../lib/i18n";

export function MusicPlayer() {
  const audioRef = useRef<HTMLAudioElement>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const location = useLocation();
  const inReader = location.pathname.startsWith("/read");
  const [position, setPosition] = useState(0);
  const [duration, setDuration] = useState(0);
  const track = usePlayerStore(currentTrack);
  const playing = usePlayerStore((state) => state.playing);
  const volume = usePlayerStore((state) => state.volume);
  const outVolume = clampVolume(volume);
  const loop = usePlayerStore((state) => state.loop);
  const shuffle = usePlayerStore((state) => state.shuffle);
  const backgroundMode = usePlayerStore((state) => state.backgroundMode);
  const positions = usePlayerStore((state) => state.positions);
  const setTracks = usePlayerStore((state) => state.setTracks);
  const musicQuery = useQuery({
    queryKey: ["music"],
    queryFn: getMusic,
    staleTime: 60_000,
  });
  const toggle = usePlayerStore((state) => state.toggle);
  const next = usePlayerStore((state) => state.next);
  const prev = usePlayerStore((state) => state.prev);
  const setPlaying = usePlayerStore((state) => state.setPlaying);
  const setVolume = usePlayerStore((state) => state.setVolume);
  const setLoop = usePlayerStore((state) => state.setLoop);
  const setShuffle = usePlayerStore((state) => state.setShuffle);
  const setBackgroundMode = usePlayerStore((state) => state.setBackgroundMode);
  const setTrackPosition = usePlayerStore((state) => state.setPosition);
  const restarts = usePlayerStore((state) => state.restarts);
  // The volume of the moment, for effects that must not run again because of it:
  // restarting them on every ducking step rebuilt the playback session and reset
  // the sleep timer.
  const outVolumeRef = useRef(outVolume);
  outVolumeRef.current = outVolume;
  const [sleepMinutes, setSleepMinutes] = useState<number | null>(null);
  const sleepUntil = useRef<number | null>(null);
  const playbackSession = useRef<ReturnType<typeof createPlaybackSession> | null>(null);
  const fadeToken = useRef(0);
  const audioRouter = useRef<ReturnType<typeof createBackgroundAudioRouter> | null>(null);
  const backgroundSync = useRef<Promise<boolean> | null>(null);

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    audioRouter.current = createBackgroundAudioRouter(audio);
    return () => {
      audioRouter.current?.dispose();
      audioRouter.current = null;
    };
  }, []);

  const syncBackgroundMode = useCallback((enabled: boolean, nextVolume: number) => {
    const router = audioRouter.current;
    if (!router) return Promise.resolve(false);
    if (!enabled) {
      backgroundSync.current = null;
      return router.sync(false, nextVolume);
    }
    if (backgroundSync.current) return backgroundSync.current;
    let request: Promise<boolean>;
    request = router.sync(true, nextVolume).finally(() => {
      if (backgroundSync.current === request) backgroundSync.current = null;
    });
    backgroundSync.current = request;
    return request;
  }, []);

  useEffect(() => {
    const activateFromUserGesture = (event: Event) => {
      const enabled = (event as CustomEvent<{ enabled: boolean }>).detail?.enabled;
      if (typeof enabled !== "boolean") return;
      void syncBackgroundMode(enabled, usePlayerStore.getState().volume).catch((error) => {
        console.error(t("Không thể bật chế độ phát nền tương thích:"), error);
        usePlayerStore.getState().setBackgroundMode(false);
        usePlayerStore.getState().setPlaying(false);
      });
    };
    window.addEventListener("v2-bgm-background-mode", activateFromUserGesture);
    return () => window.removeEventListener("v2-bgm-background-mode", activateFromUserGesture);
  }, [syncBackgroundMode]);

  useEffect(() => {
    if (!backgroundMode) return;
    const activate = () => {
      void syncBackgroundMode(true, usePlayerStore.getState().volume).catch((error) => {
        console.error(t("Không thể kích hoạt chế độ phát nền:"), error);
      });
    };
    document.addEventListener("pointerdown", activate, true);
    document.addEventListener("keydown", activate, true);
    return () => {
      document.removeEventListener("pointerdown", activate, true);
      document.removeEventListener("keydown", activate, true);
    };
  }, [backgroundMode, syncBackgroundMode]);

  useEffect(() => {
    return registerMediaSource("bgm", {
      isPlaying: () => usePlayerStore.getState().playing,
      pause: () => usePlayerStore.getState().setPlaying(false),
      resume: () => usePlayerStore.getState().setPlaying(true),
    });
  }, []);

  useEffect(() => installMediaToggle(), []);

  useEffect(() => {
    const root = document.documentElement;
    const bar = barRef.current;
    if (!bar || !inReader) return;
    const updateHeight = () => root.style.setProperty("--bgm-bar-height", `${bar.getBoundingClientRect().height}px`);
    updateHeight();
    const observer = new ResizeObserver(updateHeight);
    observer.observe(bar);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--bgm-bar-height");
    };
  }, [inReader, track]);

  useEffect(() => {
    if (musicQuery.data?.tracks) setTracks(musicQuery.data.tracks);
  }, [musicQuery.data?.tracks, setTracks]);

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    if (!track) {
      audio.pause();
      playbackSession.current?.stop();
      playbackSession.current = null;
      fadeToken.current += 1;
      audio.removeAttribute("src");
      delete audio.dataset.trackId;
      audio.load();
      setPosition(0);
      setDuration(0);
      return;
    }
    // A failed download is retried when Play is pressed, not in a loop.
    if (audio.dataset.failedId === track.id && !playing) return;
    if (audio.dataset.trackId !== track.id) {
      delete audio.dataset.failedId;
      fadeToken.current += 1;
      if (shouldResetPendingPlayback(audio.dataset.trackId || null, track.id)) {
        playbackSession.current?.stop();
      }
      audio.dataset.trackId = track.id;
      if (trackNeedsCors()) audio.crossOrigin = "anonymous";
      audioRouter.current?.setVolume(0);
      const restored = Math.min(positions[track.id] || 0, track.duration || Number.MAX_SAFE_INTEGER);
      setPosition(restored);
      setDuration(0);
      const fade = fadeToken.current;
      // The app shell downloads first (`loadTrackSrc`): a page served over https
      // cannot load an http media element at all. A browser gets the URL back
      // unchanged and streams as before.
      loadTrackSrc(track.url).then((src) => {
        if (audio.dataset.trackId !== track.id || fade !== fadeToken.current) {
          releaseTrackSrc(src);
          return;
        }
        releaseTrackSrc(audio.dataset.blobSrc || null);
        if (src.startsWith("blob:")) audio.dataset.blobSrc = src;
        else delete audio.dataset.blobSrc;
        audio.src = src;
        audio.load();
        const restorePosition = () => {
          if (audio.dataset.trackId === track.id && restored > 0) {
            audio.currentTime = restored;
          }
        };
        audio.addEventListener("loadedmetadata", restorePosition, { once: true });
        const started = performance.now();
        const fadeIn = (now: number) => {
          const progress = Math.min(1, Math.max(0, (now - started) / 400));
          if (fade === fadeToken.current && audio.dataset.trackId === track.id) {
            audioRouter.current?.setVolume(clampVolume(outVolumeRef.current * progress));
          }
          if (progress < 1 && fade === fadeToken.current) requestAnimationFrame(fadeIn);
        };
        requestAnimationFrame(fadeIn);
      }).catch(() => {
        // A failed download leaves the player idle; the row shows Play again.
        if (audio.dataset.trackId !== track.id || fade !== fadeToken.current) return;
        delete audio.dataset.trackId;
        audio.dataset.failedId = track.id;
        setPlaying(false);
      });
    }
  }, [track, positions, playing, setPlaying]);

  useEffect(() => {
    const audio = audioRef.current;
    if (!restarts || !audio) return;
    audio.currentTime = 0;
    // The crossfade that led here ended at silence.
    audioRouter.current?.setVolume(outVolumeRef.current);
  }, [restarts]);

  useEffect(() => {
    if (!sleepMinutes) {
      sleepUntil.current = null;
      audioRouter.current?.setVolume(outVolumeRef.current);
      return;
    }
    sleepUntil.current = Date.now() + sleepMinutes * 60_000;
    const timer = window.setInterval(() => {
      const audio = audioRef.current;
      const remaining = (sleepUntil.current || 0) - Date.now();
      if (!audio || remaining > 30_000) return;
      if (remaining <= 0) {
        audio.pause();
        setPlaying(false);
        setSleepMinutes(null);
        return;
      }
      audioRouter.current?.setVolume(clampVolume(outVolumeRef.current * (remaining / 30_000)));
    }, 500);
    return () => window.clearInterval(timer);
  }, [sleepMinutes, setPlaying]);

  useEffect(() => {
    if (backgroundMode) return;
    void syncBackgroundMode(false, outVolume).catch((error) => {
      console.error(t("Không thể tắt chế độ phát nền tương thích:"), error);
    });
  }, [backgroundMode, syncBackgroundMode, outVolume]);

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio || !track) return;
    if (playing) {
      let cancelled = false;
      const start = async () => {
        try {
          if (backgroundMode) await syncBackgroundMode(true, outVolumeRef.current);
          if (cancelled) return;
          playbackSession.current?.stop();
          playbackSession.current = createPlaybackSession(
            audio,
            () => {
              const state = usePlayerStore.getState();
              return { playing: state.playing, trackId: state.currentId };
            },
            () => setPlaying(false),
          );
          playbackSession.current.play(track.id);
        } catch (error) {
          if (cancelled) return;
          console.error(t("Không thể bắt đầu phát BGM:"), error);
          setPlaying(false);
        }
      };
      void start();
      return () => {
        cancelled = true;
        playbackSession.current?.stop();
        playbackSession.current = null;
      };
    } else {
      playbackSession.current?.stop();
      playbackSession.current = null;
    }
  }, [backgroundMode, playing, syncBackgroundMode, track, restarts, setPlaying]);

  useEffect(() => {
    audioRouter.current?.setVolume(outVolume);
  }, [outVolume]);

  useEffect(() => {
    if (audioRef.current) audioRef.current.loop = loop === "one";
  }, [loop]);

  // The music does not write navigator.mediaSession directly any more: the
  // read-aloud hook claims the same session while it speaks, and one writer is
  // what keeps the notification from flickering between track and chapter.
  useEffect(() => {
    if (!track) return;
    return claimMediaOwner("bgm", {
      metadata: { title: track.title, artist: track.artist || t("Nhạc nền"), album: "Translate Book" },
      next: () => crossfadeNext(),
      prev: () => crossfadePrev(),
      playbackState: playing ? "playing" : "paused",
    });
  }, [track, playing]);

  function crossfade(action: () => void) {
    const audio = audioRef.current;
    if (!audio || !playing) {
      action();
      return;
    }
    const start = audioRouter.current?.getVolume() ?? audio.volume;
    const started = performance.now();
    const fade = (now: number) => {
      const progress = Math.min(1, (now - started) / 250);
      audioRouter.current?.setVolume(clampVolume(start * (1 - progress)));
      if (progress < 1) {
        requestAnimationFrame(fade);
      } else {
        action();
      }
    };
    requestAnimationFrame(fade);
  }

  const crossfadeNext = () => crossfade(next);
  const crossfadePrev = () => crossfade(prev);

  return (
    <>
      <audio
        ref={audioRef}
        preload="metadata"
        playsInline
        onTimeUpdate={(event) => {
          const value = event.currentTarget.currentTime;
          setPosition(value);
          if (track) setTrackPosition(track.id, value);
        }}
        onLoadedMetadata={(event) => setDuration(event.currentTarget.duration || 0)}
        onPlay={() => {
          audioRouter.current?.setPlaying(true);
          setPlaying(true);
        }}
        onPause={() => audioRouter.current?.setPlaying(false)}
        onEnded={() => {
          // Finished, so the next time starts at the top: restored at its last
          // second it would end at once and skip itself.
          if (track) setTrackPosition(track.id, 0);
          const action = playbackEndAction(loop);
          if (action === "next") crossfadeNext();
          if (action === "stop") setPlaying(false);
        }}
      />

      {track ? (
        <div
          ref={barRef}
          className={cn(
            // Same horizontal geometry as the reader's TTS bar (inset-x-3 +
            // max-w-3xl) so the two floating strips line up edge to edge;
            // only the vertical offset differs.
            "fixed inset-x-3 z-40 mx-auto max-w-3xl rounded-2xl border border-line bg-surface/95 p-2 shadow-float backdrop-blur",
            inReader
              ? "bottom-[calc(0.75rem+var(--safe-bottom))]"
              : "bottom-[calc(4.75rem+var(--safe-bottom))] md:inset-x-auto md:bottom-5 md:left-[17.5rem] md:right-6 md:max-w-none",
          )}
        >
          <div className="flex min-w-0 items-center gap-2">
            <Link
              to="/music"
              className="focus-ring flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-accent/80 to-cyan-700 text-accent-ink"
              aria-label={t("Mở nhạc nền")}
            >
              <ListMusic className="h-5 w-5" />
            </Link>

            <div className="min-w-0 flex-1">
              <Link to="/music" className="block truncate text-sm font-semibold text-ink hover:underline">
                {track.title}
              </Link>
              <div className="truncate text-xs text-muted">
                {track.artist || t("Nhạc nền")} · {formatDuration(track.duration || duration)}
              </div>

            </div>

            <div className="hidden items-center gap-1 sm:flex">
              <button className="focus-ring rounded-lg p-2 text-muted hover:bg-surface-2 hover:text-ink" onClick={crossfadePrev} aria-label={t("Bài trước")}>
                <SkipBack className="h-4 w-4" />
              </button>
              <button
                className="focus-ring flex h-9 w-9 items-center justify-center rounded-full bg-accent text-accent-ink hover:brightness-110"
                onClick={toggle}
                aria-label={playing ? t("Tạm dừng") : t("Phát")}
              >
                {playing ? <Pause className="h-4 w-4" /> : <Play className="ml-0.5 h-4 w-4" />}
              </button>
              <button className="focus-ring rounded-lg p-2 text-muted hover:bg-surface-2 hover:text-ink" onClick={crossfadeNext} aria-label={t("Bài tiếp")}>
                <SkipForward className="h-4 w-4" />
              </button>
            </div>

            <button
              className="focus-ring flex h-9 w-9 items-center justify-center rounded-full bg-accent text-accent-ink sm:hidden"
              onClick={toggle}
              aria-label={playing ? t("Tạm dừng") : t("Phát")}
            >
              {playing ? <Pause className="h-4 w-4" /> : <Play className="ml-0.5 h-4 w-4" />}
            </button>
            <div className="hidden items-center gap-1 sm:flex">
              <button
                className={cn("focus-ring rounded-lg p-2 text-faint hover:text-ink", shuffle && "bg-accent-soft text-accent")}
                onClick={() => setShuffle(!shuffle)}
                aria-label={t("Phát ngẫu nhiên")}
                aria-pressed={shuffle}
              >
                <Shuffle className="h-4 w-4" />
              </button>
              <SleepTimerButton
                minutes={sleepMinutes}
                onChange={setSleepMinutes}
              />
            </div>

            <div className="hidden items-center gap-2 md:flex">
              <Volume2 className="h-4 w-4 text-faint" />
              <input
                className="h-1 w-24 accent-[var(--color-accent)]"
                type="range"
                min="0"
                max="100"
                value={Math.round(volume * 100)}
                onChange={(event) => setVolume(Number(event.target.value) / 100)}
                aria-label={t("Âm lượng nhạc")}
              />
            </div>
            <button
              className={cn(
                "focus-ring hidden rounded-lg p-2 md:block",
                loop !== "off" ? "bg-accent-soft text-accent" : "text-faint hover:text-ink",
              )}
              onClick={() => setLoop(loop === "off" ? "one" : loop === "one" ? "all" : "off")}
              aria-pressed={loop !== "off"}
              title={loop === "one" ? t("Lặp bài") : loop === "all" ? t("Lặp tất cả") : t("Tắt lặp")}
            >
              {loop === "one" ? <Repeat1 className="h-4 w-4" /> : <Repeat className="h-4 w-4" />}
            </button>
          </div>

          <div className="mt-1 flex min-w-0 items-center gap-1 sm:hidden">
            <Volume2 className="h-4 w-4 shrink-0 text-faint" />
            <input
              className="h-1 min-w-0 flex-1 accent-[var(--color-accent)]"
              type="range"
              min="0"
              max="100"
              value={Math.round(volume * 100)}
              onChange={(event) => setVolume(Number(event.target.value) / 100)}
              aria-label={t("Âm lượng nhạc")}
            />
            <span className="w-8 shrink-0 text-right text-xs tabular-nums text-muted">{Math.round(volume * 100)}%</span>
            <button
              className={cn("focus-ring rounded-lg p-2 text-faint", shuffle && "bg-accent-soft text-accent")}
              onClick={() => setShuffle(!shuffle)}
              aria-label={t("Phát ngẫu nhiên")}
              aria-pressed={shuffle}
            >
              <Shuffle className="h-4 w-4" />
            </button>
            <SleepTimerButton
              minutes={sleepMinutes}
              onChange={setSleepMinutes}
              compact
            />
            <button
              className={cn("focus-ring rounded-lg p-2 text-faint", loop !== "off" && "bg-accent-soft text-accent")}
              onClick={() => setLoop(loop === "off" ? "one" : loop === "one" ? "all" : "off")}
              aria-label={loop === "one" ? t("Lặp bài") : loop === "all" ? t("Lặp tất cả") : t("Tắt lặp")}
              title={loop === "one" ? t("Lặp bài") : loop === "all" ? t("Lặp tất cả") : t("Tắt lặp")}
            >
              {loop === "one" ? <Repeat1 className="h-4 w-4" /> : <Repeat className="h-4 w-4" />}
            </button>
          </div>

          <div
            className="mt-1 h-0.5 w-full overflow-hidden rounded-full bg-surface-3"
            aria-label={t("Tiến trình phát")}
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={duration || track.duration || 0}
            aria-valuenow={position}
          >
            <div
              className="h-full rounded-full bg-accent transition-[width] duration-300"
              style={{ width: `${duration > 0 ? Math.min(100, (position / duration) * 100) : 0}%` }}
            />
          </div>

        </div>
      ) : null}
    </>
  );
}
