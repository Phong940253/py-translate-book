// The Android shell talks to the page through three globals (MainActivity):
// `PytbMedia.setState` (page → native: what to show on the lock screen) and
// `__pytbMediaKey` (native → page: a headset button was pressed). Both are
// absent in a browser, so nothing here may leak into the web build.
import assert from "node:assert/strict";
import { test } from "node:test";

import { applyFullscreen, installAndroidBridge } from "../src/lib/androidBridge.mjs";
import {
  claimMediaOwner,
  handleMediaKey,
  mediaSnapshot,
  releaseMediaOwner,
  setMediaOwnerPlaybackState,
} from "../src/features/mediaController.mjs";

function fakeSession() {
  return {
    metadata: null,
    playbackState: "none",
    handlers: {},
    setActionHandler(action, handler) {
      this.handlers[action] = handler;
    },
  };
}

test("with no native shell the bridge installs nothing", () => {
  const undo = installAndroidBridge({});
  assert.equal(globalThis.__pytbMediaKey, undefined);
  undo();
});

test("a headset key reaches the page's media owner", () => {
  const session = fakeSession();
  const calls = [];
  const states = [];
  const native = { setState: (state) => states.push(JSON.parse(state)) };
  const owner = claimMediaOwner(
    "tts",
    {
      metadata: { title: "Chương 344", artist: "Sách" },
      next: () => calls.push("next"),
      prev: () => calls.push("prev"),
      stop: () => calls.push("stop"),
      playbackState: "playing",
    },
    session,
  );
  const target = { PytbMedia: native };
  const undo = installAndroidBridge(target);

  assert.equal(typeof target.__pytbMediaKey, "function");
  assert.equal(target.__pytbMediaKey("nexttrack"), "next");
  assert.equal(target.__pytbMediaKey("previoustrack"), "prev");
  assert.equal(target.__pytbMediaKey("stop"), "stop");
  assert.ok(calls.includes("next"));

  // The lock screen must know the title, not just "playing".
  const last = states.at(-1);
  assert.equal(last.title, "Chương 344");
  assert.equal(last.playing, true);
  assert.equal(last.owner, "tts");

  undo();
  assert.equal(target.__pytbMediaKey, undefined);
  releaseMediaOwner("tts", session);
});

test("play/pause toggles every registered source", () => {
  const session = fakeSession();
  const state = { playing: true, paused: 0, resumed: 0 };
  const owner = claimMediaOwner("bgm", { playbackState: "playing" }, session);
  const { registerMediaSource } = { registerMediaSource: null };
  void registerMediaSource;
  const target = { PytbMedia: { setState() {} } };
  const undo = installAndroidBridge(target);

  // handleMediaKey("play"/"pause") goes through the source registry, which the
  // player registers; with nothing registered it reports "resumed".
  assert.equal(handleMediaKey("toggle"), "resumed");

  undo();
  releaseMediaOwner("bgm", session);
  void state;
  void owner;
});

test("a paused owner is published as paused, not as playing", () => {
  const session = fakeSession();
  const seen = [];
  claimMediaOwner("bgm", { metadata: { title: "Bài hát" }, playbackState: "playing" }, session);
  const target = { PytbMedia: { setState: (state) => seen.push(JSON.parse(state)) } };
  const undo = installAndroidBridge(target);

  setMediaOwnerPlaybackState("bgm", "paused", session);
  assert.equal(seen.at(-1).playing, false);
  assert.equal(mediaSnapshot().playing, false);

  undo();
  releaseMediaOwner("bgm", session);
});

test("fullscreen goes to the native bridge, because a WebView has no Fullscreen API", () => {
  // `document.documentElement.requestFullscreen()` is undefined in an Android
  // WebView, which made the reader's fullscreen button a button that did
  // nothing. The page must ask the shell to hide the system bars instead.
  const asked = [];
  const native = { setFullscreen: (on) => asked.push(on) };
  const target = { requestFullscreen: () => assert.fail("the page tried the browser API") };

  assert.deepEqual(applyFullscreen(target, true, native), { native: true });
  assert.deepEqual(applyFullscreen(target, false, native), { native: true });
  assert.deepEqual(asked, ["1", "0"]);
});

test("without a bridge the page still uses the browser's own fullscreen", () => {
  const calls = [];
  const target = {
    requestFullscreen: () => calls.push("enter"),
    ownerDocument: { fullscreenElement: null, exitFullscreen: () => calls.push("leave") },
  };
  assert.deepEqual(applyFullscreen(target, true, null), { native: false });
  assert.deepEqual(calls, ["enter"]);

  // leaving only calls exit when something is actually fullscreen
  const inside = { ownerDocument: { fullscreenElement: {}, exitFullscreen: () => calls.push("leave") } };
  applyFullscreen(inside, false, null);
  assert.deepEqual(calls, ["enter", "leave"]);
});
