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
