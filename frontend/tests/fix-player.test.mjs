// The players: Android's adapter, the shared media session, the music queue.
import test, { mock } from "node:test";
import assert from "node:assert/strict";
import { installBrowser, load } from "./helpers/browser.mjs";

installBrowser();
const { NativeChapterAudio } = await load("features/reader/audio/nativeAudio.ts");
const media = await load("features/mediaController.mjs");
const { usePlayerStore } = await load("features/music/playerStore.ts");

test("the previous chapter's deadline never fails the next one (M51)", () => {
  mock.timers.enable({ apis: ["setTimeout", "setInterval"] });
  try {
    const state = { active: true, playing: true, position: 0, duration: 0 };
    window.PytbAudio = {
      state: () => JSON.stringify(state),
      play() {}, pause() {}, resume() {}, stop() {}, seek() {}, setRate() {}, queue() {},
    };
    const audio = new NativeChapterAudio();
    let errors = 0;
    audio.addEventListener("error", () => { errors += 1; });
    audio.source = "http://h/a?n=1";
    mock.timers.tick(10_000);
    audio.source = "http://h/a?n=2";
    mock.timers.tick(4_000);
    assert.equal(errors, 0, "chapter 2 was failed by chapter 1's timer");
    mock.timers.tick(9_000);
    assert.equal(errors, 1, "its own deadline still applies");
  } finally {
    mock.timers.reset();
    delete window.PytbAudio;
  }
});

test("a WebView without a media session still hears about a pause (M52)", () => {
  const release = media.claimMediaOwner("bgm", { metadata: { title: "x" }, playbackState: "playing" }, null);
  let told = 0;
  const off = media.onMediaChange(() => { told += 1; });
  media.setMediaOwnerPlaybackState("bgm", "paused", null);
  assert.equal(media.mediaSnapshot().playing, false);
  assert.equal(told, 1);
  off();
  release();
});

test("next on the only track starts it over (M39)", () => {
  const store = usePlayerStore;
  store.setState({ tracks: [{ id: "a" }], currentId: "a", playing: true, shuffle: false });
  const before = store.getState().restarts;
  store.getState().next();
  assert.equal(store.getState().restarts, before + 1);
  store.getState().prev();
  assert.equal(store.getState().restarts, before + 2);
});

test("shuffle never picks the track that just played (M39)", () => {
  const store = usePlayerStore;
  store.setState({ tracks: [{ id: "a" }, { id: "b" }, { id: "c" }], currentId: "a", shuffle: true });
  for (let i = 0; i < 60; i += 1) {
    const { currentId, restarts } = store.getState();
    store.getState().next();
    assert.notEqual(store.getState().currentId, currentId);
    assert.equal(store.getState().restarts, restarts);
  }
});
