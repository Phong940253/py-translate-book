/**
 * Chapter audio played by Android, not by the WebView.
 *
 * Inside the app the page is frozen as soon as the screen goes dark — rendering
 * stops, timers stop, and with them the code that would load the next chapter.
 * A music app does not have that problem: its audio is decoded by the platform
 * from a foreground service. `PytbAudio` is that service (`PlaybackService`), and
 * this module is a drop-in for the `<audio>` element the reader already drives,
 * so the card, the resume-a-sentence logic and "read from here" keep working
 * unchanged while the sound comes from native.
 *
 * The surface below is only what `useChapterBundle.playBundle` touches. Anything
 * else — the sentence-per-blob fallback on a cold chapter, blob URLs from the
 * offline packs — keeps using the real element: `blob:` cannot be handed to
 * `MediaPlayer`.
 */

export type NativeMeta = { title: string; subtitle: string; chapter: number };

type NativeState = {
  active: boolean;
  playing: boolean;
  ended: boolean;
  position: number;
  duration: number;
  chapter: number;
  rate: number;
  error: string;
};

type NativeBridge = {
  state(): string;
  /** `queueJson` is `[{url, chapter}]` for the chapters after this one, so a
   *  screen-off session crosses the chapter boundary instead of stopping. */
  play(url: string, title: string, subtitle: string, chapter: number, rate: number,
       start: number, queueJson: string): void;
  /** More chapters for the session already running (the queue handed to
   *  `play()` is only two deep; a long listen runs dry without this). */
  queue(queueJson: string): void;
  pause(): void;
  resume(): void;
  stop(): void;
  seek(seconds: number): void;
  setRate(rate: number): void;
};

/** Milliseconds between polls. 250 ms matches `timeupdate`'s own cadence and is
 *  what the sentence highlight already tolerates; faster costs battery for no
 *  visible gain. */
const POLL_MS = 250;

/** How long to wait for a duration before calling the native start a failure.
 *  The service downloads the chapter first (1-3 s on the LAN), so this is
 *  generous; it only exists so the page never hangs without painting. */
const METADATA_TIMEOUT_MS = 12000;

/**
 * The injected bridge, or null in a browser.
 *
 * Not `typeof bridge.state === "function"`: a WebView `JavascriptInterface`
 * object exposes its methods, but the engine reports them as `object`, so that
 * check silently disabled the whole native path (the app played through the
 * element and looked fine until the screen went off). The probe is a real call.
 */
export function nativeBridge(): NativeBridge | null {
  const bridge = (window as unknown as { PytbAudio?: NativeBridge }).PytbAudio;
  if (!bridge) return null;
  try {
    bridge.state();
    return bridge;
  } catch {
    return null;
  }
}

export function hasNativeAudio(): boolean {
  return nativeBridge() !== null;
}

export function nativeState(): NativeState | null {
  const bridge = nativeBridge();
  if (!bridge) return null;
  try {
    return JSON.parse(bridge.state()) as NativeState;
  } catch {
    return null;
  }
}

/** Top up the chapters a running session may cross into. */
export function nativeExtendQueue(tracks: Array<{ url: string; chapter: number }>): void {
  const bridge = nativeBridge();
  if (!bridge || !tracks.length) return;
  try {
    bridge.queue(JSON.stringify(tracks));
  } catch {
    // An older bridge without `queue` keeps its two-chapter queue.
  }
}

export function nativePause(): void {
  nativeBridge()?.pause();
}

export function nativeResume(): void {
  nativeBridge()?.resume();
}

export function nativeStop(): void {
  nativeBridge()?.stop();
}

export function nativeSetRate(rate: number): void {
  nativeBridge()?.setRate(rate);
}

/** Pause the platform player and report where it stopped, for "tiếp tục".
 *  `null` when the element, not the service, is the one playing. */
export function pauseNativeAt(item: number | null):
  { src: string; time: number; item: number | null } | null {
  if (!nativeActive()) return null;
  const position = nativeState()?.position ?? 0;
  nativePause();
  return { src: "", time: position, item };
}

/** Resume the platform player; false when it is not the one playing. */
export function resumeNative(): boolean {
  if (!nativeActive()) return false;
  nativeResume();
  return true;
}

/** True while a native chapter is the thing making sound. */
export function nativeActive(): boolean {
  const state = nativeState();
  return Boolean(state?.active);
}

/** A URL the platform player can open, unlike a `blob:` from the page's cache. */
export function playableNatively(url: string | undefined): boolean {
  return hasNativeAudio() && /^https?:\/\//i.test(String(url || ""));
}

function chapterOf(url: string): number {
  try {
    return Number(new URL(url).searchParams.get("n") || 0);
  } catch {
    return 0;
  }
}

/**
 * The `<audio>` stand-in. It owns no media; it translates the element's small
 * API into bridge calls plus a poll, and turns poll results back into the events
 * `playBundle` listens for (`loadedmetadata`, `timeupdate`, `ended`, `error`).
 */
export class NativeChapterAudio {
  src = "";
  /** The element's own `currentSrc`; kept for the resume bookkeeping. */
  currentSrc = "";
  duration = 0;
  playbackRate = 1;
  defaultPlaybackRate = 1;
  preservesPitch = true;
  preload = "auto";
  volume = 1;
  muted = false;

  private listeners = new Map<string, Set<() => void>>();
  private timer: number | null = null;
  private metadataTimer: number | null = null;
  private loaded = false;
  private stopped = false;
  private position = 0;
  private pendingSeek = 0;
  private meta: NativeMeta = { title: "", subtitle: "", chapter: 0 };
  /** Chapters to continue with after this one (built by the caller). */
  private queue: Array<{ url: string; chapter: number }> = [];
  private rate = 1;

  constructor() {
    this.poll = this.poll.bind(this);
  }

  /** What the notification shows. Set before `src` so the first `play()` has it. */
  setMeta(meta: NativeMeta): void {
    this.meta = meta;
  }

  /** Chapters the service should play after this one, without the page. */
  setQueue(queue: Array<{ url: string; chapter: number }>): void {
    this.queue = queue;
  }

  private start(url: string, start: number): void {
    const bridge = nativeBridge();
    if (!bridge) return;
    bridge.play(url, this.meta.title, this.meta.subtitle,
      this.meta.chapter || chapterOf(url), this.rate, start, JSON.stringify(this.queue));
  }

  addEventListener(name: string, listener: () => void, options?: { once?: boolean }): void {
    const set = this.listeners.get(name) || new Set();
    const entry = options?.once
      ? () => { set.delete(entry); listener(); }
      : listener;
    set.add(entry);
    this.listeners.set(name, set);
  }

  removeEventListener(name: string, listener: () => void): void {
    this.listeners.get(name)?.delete(listener);
  }

  get currentTime(): number {
    return this.position;
  }

  set currentTime(seconds: number) {
    this.position = seconds;
    this.pendingSeek = seconds;
    if (this.loaded) {
      nativeBridge()?.seek(seconds);
      this.pendingSeek = 0;
    }
  }

  get paused(): boolean {
    return Boolean(nativeState()?.playing) === false;
  }

  /** Assigning `src` is what starts the platform player: it has to prepare before
   *  it can report a duration, and `playBundle` waits for exactly that. */
  set source(value: string) {
    this.src = value;
    this.currentSrc = value;
    this.loaded = false;
    this.stopped = false;
    this.duration = 0;
    this.position = 0;
    // The deadline counts from this file, not from whatever was loading before.
    this.stopPolling();
    if (!value) return;
    const bridge = nativeBridge();
    if (!bridge) return;
    this.start(value, this.pendingSeek);
    this.startPolling();
  }

  get source(): string {
    return this.src;
  }

  play(): Promise<void> {
    const bridge = nativeBridge();
    if (!bridge) return Promise.reject(new Error("native player unavailable"));
    if (!this.pendingSeek) {
      bridge.resume();
    } else {
      this.start(this.src, this.pendingSeek);
      this.pendingSeek = 0;
    }
    this.startPolling();
    return Promise.resolve();
  }

  pause(): void {
    nativeBridge()?.pause();
  }

  load(): void {
    this.loaded = false;
    this.duration = 0;
    this.position = 0;
  }

  removeAttribute(name: string): void {
    if (name === "src") {
      this.src = "";
      this.currentSrc = "";
    }
  }

  setPlaybackRate(rate: number): void {
    this.playbackRate = rate;
    this.rate = rate;
    nativeBridge()?.setRate(rate);
  }

  /** Stop the poll and the sound: a new session owns the player from here. */
  dispose(): void {
    this.stopped = true;
    this.stopPolling();
    nativeBridge()?.stop();
  }

  private startPolling(): void {
    if (this.timer != null || this.stopped) return;
    this.timer = window.setInterval(this.poll, POLL_MS);
    // A service that never reports a duration (prepare failed, the download was
    // an error page, the process was killed) would leave `playBundle` waiting
    // forever — and a session that never starts also never paints, which looks
    // exactly like "no highlight while reading aloud". Fail loudly instead so
    // the caller falls back to the sentence stream.
    // Kept, so it can be cancelled: left running it fired into the *next*
    // chapter, whose file was still downloading, and failed a healthy session.
    this.metadataTimer = window.setTimeout(() => {
      this.metadataTimer = null;
      if (!this.loaded && !this.stopped) {
        this.stopPolling();
        this.emit("error");
      }
    }, METADATA_TIMEOUT_MS);
  }

  private stopPolling(): void {
    if (this.timer != null) {
      window.clearInterval(this.timer);
      this.timer = null;
    }
    this.clearDeadline();
  }

  private clearDeadline(): void {
    if (this.metadataTimer == null) return;
    window.clearTimeout(this.metadataTimer);
    this.metadataTimer = null;
  }

  private emit(name: string): void {
    for (const listener of Array.from(this.listeners.get(name) || [])) {
      try {
        listener();
      } catch {
        // A listener that throws must not stop the poll: the next tick is the
        // card's only chance to catch up.
      }
    }
  }

  private poll(): void {
    const state = nativeState();
    if (!state) return;
    // Order matters: the chapter can *finish* and a queued follow-up fail in the
    // same breath (the last chapter of a book has no next one, and the server
    // answers 400 for it). Reporting that as an error sent the reader back to
    // the sentence stream — it re-read the chapter it had just finished and the
    // highlight looked broken. A finished chapter is a finished chapter.
    if (state.ended) {
      this.stopPolling();
      this.emit("ended");
      return;
    }
    if (state.error && !this.loaded) {
      this.stopPolling();
      this.emit("error");
      return;
    }
    // The service stops itself on a failed prepare/download: nothing will ever
    // arrive, so stop pretending the session is alive.
    if (!this.loaded && !state.active) {
      this.stopPolling();
      this.emit("error");
      return;
    }
    if (!this.loaded && state.duration > 0) {
      this.loaded = true;
      this.clearDeadline();
      this.duration = state.duration;
      this.emit("loadedmetadata");
      return;
    }
    if (!this.loaded) return;
    this.position = state.position;
    if (state.duration > 0) this.duration = state.duration;
    if (state.playing) this.emit("timeupdate");
  }
}

/** One chapter at a time, so one adapter is enough. */
let shared: NativeChapterAudio | null = null;

export function nativeChapterAudio(): NativeChapterAudio {
  if (!shared) shared = new NativeChapterAudio();
  return shared;
}
