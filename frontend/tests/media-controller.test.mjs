import test from "node:test";
import assert from "node:assert/strict";

const controller = await import("../src/features/mediaController.mjs");

function source(initial = false) {
  let playing = initial;
  return {
    isPlaying: () => playing,
    pause: () => { playing = false; },
    resume: () => { playing = true; },
    playing: () => playing,
  };
}

test("headset toggle pauses both BGM and TTS", () => {
  const bgm = source(true);
  const tts = source(true);
  const removeBgm = controller.registerMediaSource("test-bgm", bgm);
  const removeTts = controller.registerMediaSource("test-tts", tts);
  assert.equal(controller.toggleAllMedia(), "paused");
  assert.equal(bgm.playing(), false);
  assert.equal(tts.playing(), false);
  removeBgm();
  removeTts();
});

test("second headset toggle resumes both previously playing sources", () => {
  const bgm = source(true);
  const tts = source(true);
  const removeBgm = controller.registerMediaSource("test-bgm-2", bgm);
  const removeTts = controller.registerMediaSource("test-tts-2", tts);
  controller.toggleAllMedia();
  assert.equal(controller.toggleAllMedia(), "resumed");
  assert.equal(bgm.playing(), true);
  assert.equal(tts.playing(), true);
  removeBgm();
  removeTts();
});

test("only currently playing source is paused", () => {
  const bgm = source(true);
  const tts = source(false);
  const removeBgm = controller.registerMediaSource("test-bgm-3", bgm);
  const removeTts = controller.registerMediaSource("test-tts-3", tts);
  controller.toggleAllMedia();
  controller.toggleAllMedia();
  assert.equal(bgm.playing(), true);
  assert.equal(tts.playing(), false);
  removeBgm();
  removeTts();
});

test("unregistered sources are not resumed", () => {
  const bgm = source(true);
  const removeBgm = controller.registerMediaSource("test-bgm-4", bgm);
  controller.toggleAllMedia();
  removeBgm();
  assert.equal(controller.toggleAllMedia(), "resumed");
  assert.equal(bgm.playing(), false);
});

test("a paused BGM does not resume when TTS was the only active source", () => {
  const bgm = source(false);
  const tts = source(true);
  const removeBgm = controller.registerMediaSource("test-bgm-5", bgm);
  const removeTts = controller.registerMediaSource("test-tts-5", tts);
  controller.toggleAllMedia();
  controller.toggleAllMedia();
  assert.equal(bgm.playing(), false);
  assert.equal(tts.playing(), true);
  removeBgm();
  removeTts();
});

function fakeSession() {
  const calls = [];
  return {
    metadata: null,
    playbackState: "none",
    calls,
    setActionHandler(action, handler) {
      calls.push([action, handler === null ? "cleared" : "set"]);
    },
  };
}

test("read-aloud outranks the music for the single media session", () => {
  const session = fakeSession();
  let bgmNext = 0;
  let ttsNext = 0;
  const releaseBgm = controller.claimMediaOwner(
    "bgm",
    { metadata: { title: "Track" }, next: () => { bgmNext += 1; } },
    session,
  );
  const releaseTts = controller.claimMediaOwner(
    "tts",
    { metadata: { title: "Chương 3" }, next: () => { ttsNext += 1; } },
    session,
  );
  try {
    assert.equal(controller.mediaOwner(), "tts");
    assert.equal(session.metadata.title, "Chương 3");
  } finally {
    releaseTts();
  }
  // The music takes the session back, metadata and buttons included.
  assert.equal(controller.mediaOwner(), "bgm");
  assert.equal(session.metadata.title, "Track");
  releaseBgm();
  assert.equal(controller.mediaOwner(), null);
  assert.equal(session.metadata, null);
  assert.equal(bgmNext, 0);
  assert.equal(ttsNext, 0);
});

test("a lower priority claim never steals metadata from the reader", () => {
  const session = fakeSession();
  const releaseTts = controller.claimMediaOwner("tts", { metadata: { title: "Chương 9" } }, session);
  const releaseBgm = controller.claimMediaOwner("bgm", { metadata: { title: "Track 2" } }, session);
  try {
    assert.equal(controller.mediaOwner(), "tts");
    assert.equal(session.metadata.title, "Chương 9");
  } finally {
    releaseTts();
    releaseBgm();
  }
  assert.equal(controller.mediaOwner(), null);
});

test("re-claiming the same owner updates metadata without clearing handlers", () => {
  const session = fakeSession();
  const release = controller.claimMediaOwner("tts", { metadata: { title: "Chương 1" }, next: () => {} }, session);
  try {
    session.calls.length = 0;
    const releaseAgain = controller.claimMediaOwner("tts", { metadata: { title: "Chương 2" }, next: () => {} }, session);
    assert.equal(session.metadata.title, "Chương 2");
    assert.deepEqual(session.calls.filter(([, state]) => state === "cleared"), []);
    releaseAgain();
  } finally {
    release();
  }
});

test("releasing a non-owner leaves the current owner alone", () => {
  const session = fakeSession();
  const releaseTts = controller.claimMediaOwner("tts", { metadata: { title: "Chương 5" } }, session);
  try {
    controller.releaseMediaOwner("bgm", session);
    assert.equal(controller.mediaOwner(), "tts");
    assert.equal(session.metadata.title, "Chương 5");
  } finally {
    releaseTts();
  }
});
