// The background music keeps the volume the user chose.
//
// Read-aloud used to duck the BGM to 22 % while it spoke ("a quiet bed under
// the narration"). That was removed on request: two audio sources that play
// together are mixed at the volumes the user set, and the app never adjusts
// one behind the user's back. This is a source guard, not a behaviour test —
// re-adding a duck factor has to delete this file on purpose.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const player = new URL("../src/features/music/MusicPlayer.tsx", import.meta.url);
const store = new URL("../src/features/music/playerStore.ts", import.meta.url);
const reader = new URL("../src/features/reader/ReaderPage.tsx", import.meta.url);

test("the music player does not scale the user volume", async () => {
  const source = await readFile(player, "utf8");
  assert.doesNotMatch(source, /DUCK_FACTOR|ducked/i, "no duck factor in MusicPlayer");
  assert.match(
    source,
    /const outVolume = clampVolume\(volume\);/,
    "outVolume must be exactly the stored volume",
  );
});

test("the player store has no ducking state", async () => {
  const source = await readFile(store, "utf8");
  assert.doesNotMatch(source, /ducked|setDucked/, "ducked must not come back to the store");
});

test("the reader does not touch the music volume when it speaks", async () => {
  const source = await readFile(reader, "utf8");
  assert.doesNotMatch(
    source,
    /setMusicDucked|setDucked/,
    "read-aloud must not duck the BGM",
  );
});
