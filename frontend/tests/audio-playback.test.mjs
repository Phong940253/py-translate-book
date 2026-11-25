import test from "node:test";
import assert from "node:assert/strict";

const source = await import("../src/features/music/audioPlayback.mjs");
const base = await import("../src/lib/apiBase.mjs");

test("does not start before the user requested playback", () => {
  assert.equal(source.canStartPlayback(false, "a", "a", 4), false);
});

test("does not start a stale track after a rapid track switch", () => {
  assert.equal(source.canStartPlayback(true, "b", "a", 4), false);
});

test("does not start while the media element has not reached canplay", () => {
  assert.equal(source.canStartPlayback(true, "a", "a", 2), false);
});

test("starts the current track once canplay is available", () => {
  assert.equal(source.canStartPlayback(true, "a", "a", 3), true);
});

test("ignores AbortError caused by replacing a source", () => {
  assert.equal(source.classifyPlaybackError(new DOMException("replaced", "AbortError")), "ignore");
});

test("pauses state when autoplay is genuinely blocked", () => {
  assert.equal(source.classifyPlaybackError(new DOMException("blocked", "NotAllowedError")), "pause");
});

test("retries transient media errors", () => {
  assert.equal(source.classifyPlaybackError(new Error("network interrupted")), "retry");
});

test("retries unknown play failures instead of silently pausing", () => {
  assert.equal(source.classifyPlaybackError({ name: "NetworkError" }), "retry");
});

test("loop one uses native audio looping", () => {
  assert.equal(source.playbackEndAction("one"), "native");
});

test("loop all advances to the next track", () => {
  assert.equal(source.playbackEndAction("all"), "next");
});

test("loop off stops at the end", () => {
  assert.equal(source.playbackEndAction("off"), "stop");
});

test("stale events cannot start a track after pause", () => {
  assert.equal(source.canStartPlayback(false, "a", "a", 4), false);
});

test("resets a pending play request when switching tracks", () => {
  assert.equal(source.shouldResetPendingPlayback("a", "b"), true);
});

test("does not reset pending playback for the same track", () => {
  assert.equal(source.shouldResetPendingPlayback("a", "a"), false);
});

test("does not treat initial playback as a track switch", () => {
  assert.equal(source.shouldResetPendingPlayback(null, "a"), false);
});

test("clamps negative fade values to silence", () => {
  assert.equal(source.clampVolume(-0.00315), 0);
});

test("clamps fade values above the media volume range", () => {
  assert.equal(source.clampVolume(1.25), 1);
});

test("turns non-finite volume values into silence", () => {
  assert.equal(source.clampVolume(Number.NaN), 0);
});

class FakeAudio {
  constructor() {
    this.readyState = 0;
    this.paused = true;
    this.listeners = new Map();
    this.playCalls = 0;
    this.playQueue = [];
  }
  addEventListener(name, callback) {
    const callbacks = this.listeners.get(name) || new Set();
    callbacks.add(callback);
    this.listeners.set(name, callbacks);
  }
  removeEventListener(name, callback) {
    this.listeners.get(name)?.delete(callback);
  }
  emit(name) {
    for (const callback of [...(this.listeners.get(name) || [])]) callback();
  }
  play() {
    this.playCalls += 1;
    const next = this.playQueue.shift() || Promise.resolve();
    return next.then(() => {
      this.paused = false;
    });
  }
  pause() {
    this.paused = true;
  }
}

const state = (trackId, playing = true) => ({ trackId, playing });

test("fake audio starts after canplay, not before", async () => {
  const audio = new FakeAudio();
  let current = state("a");
  const session = source.createPlaybackSession(audio, () => current, () => {});
  session.play("a");
  assert.equal(audio.playCalls, 0);
  audio.readyState = 3;
  audio.emit("canplay");
  await Promise.resolve();
  assert.equal(audio.playCalls, 1);
});

test("stale canplay from the previous track cannot start audio", async () => {
  const audio = new FakeAudio();
  let current = state("a");
  const session = source.createPlaybackSession(audio, () => current, () => {});
  session.play("a");
  current = state("b");
  session.play("b");
  audio.readyState = 3;
  audio.emit("canplay");
  await Promise.resolve();
  assert.equal(audio.playCalls, 1);
});

test("pending play is not allowed to block a later retry", async () => {
  const audio = new FakeAudio();
  let resolvePlay;
  audio.playQueue.push(new Promise((resolve) => { resolvePlay = resolve; }));
  const current = state("a");
  const session = source.createPlaybackSession(audio, () => current, () => {});
  audio.readyState = 3;
  session.play("a");
  await Promise.resolve();
  assert.equal(audio.playCalls, 1);
  resolvePlay();
  await Promise.resolve();
  assert.equal(audio.paused, false);
});

test("pause cancels delayed canplay playback", async () => {
  const audio = new FakeAudio();
  let current = state("a");
  const session = source.createPlaybackSession(audio, () => current, () => {});
  session.play("a");
  current = state("a", false);
  session.stop();
  audio.readyState = 3;
  audio.emit("canplay");
  await Promise.resolve();
  assert.equal(audio.playCalls, 0);
});

test("stalled media retries while the user is still playing", async () => {
  const audio = new FakeAudio();
  const current = state("a");
  const session = source.createPlaybackSession(audio, () => current, () => {}, { retryDelay: 0 });
  audio.readyState = 3;
  session.play("a");
  await Promise.resolve();
  audio.paused = true;
  audio.emit("stalled");
  await new Promise((resolve) => setTimeout(resolve, 5));
  assert.equal(audio.playCalls, 2);
});

test("a track URL points at the server, not at the app shell's own origin", () => {
  // The Android shell serves the bundle from https://localhost, so the relative
  // path a track carries resolved to Capacitor's asset server: the element got
  // a 206 with foreign bytes and failed with MEDIA_ERR_SRC_NOT_SUPPORTED (4).
  base.setApiBase("http://192.168.1.96:5000");
  try {
    assert.equal(source.trackSource("/api/music/file/abc"), "http://192.168.1.96:5000/api/music/file/abc");
    assert.equal(source.trackNeedsCors(), true);
    assert.equal(source.trackSource("https://cdn.example/song.mp3"), "https://cdn.example/song.mp3");
  } finally {
    base.setApiBase("");
  }
  assert.equal(source.trackSource("/api/music/file/abc"), "/api/music/file/abc");
  assert.equal(source.trackNeedsCors(), false);
});

test("the app shell downloads a track instead of handing the element an http URL", () => {
  // Measured on the emulator: with an http src the element answered
  // MEDIA_ERR_SRC_NOT_SUPPORTED (4) and the music never made a sound, because a
  // page on https://localhost may not load http media.
  base.setApiBase("http://192.168.1.96:5000");
  try {
    assert.equal(source.trackLoadKind(), "fetch");
    assert.equal(source.trackSource("/api/music/file/abc"), "http://192.168.1.96:5000/api/music/file/abc");
  } finally {
    base.setApiBase("");
  }
  assert.equal(source.trackLoadKind(), "direct");
});
