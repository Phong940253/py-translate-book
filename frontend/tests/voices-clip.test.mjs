/**
 * The clip rules the voices page enforces before an upload leaves the browser.
 *
 * The server repeats these checks (pytb/tts/voicestore.py) and is the authority;
 * the point of testing them here is that a wrong file gets a sentence, not a
 * 25 MB round-trip.
 */

import test from "node:test";
import assert from "node:assert/strict";

import {
  MAX_CLIP_BYTES,
  formatCreated,
  formatSeconds,
  clipError,
  nameError,
  sortVoices,
} from "../src/features/voices/voiceClip.mjs";

const file = (name, size = 200_000) => ({ name, size });

test("a normal clip is accepted", () => {
  assert.equal(clipError(file("minh-anh.wav")), null);
  assert.equal(clipError(file("GHI-AM.MP3")), null, "extension check must ignore case");
  assert.equal(clipError(file("giọng.m4a")), null, "a non-ascii name is still a name");
});

test("no file is a sentence, not a crash", () => {
  assert.match(clipError(null), /Chưa chọn/);
  assert.match(clipError(undefined), /Chưa chọn/);
});

test("a non-audio file is refused by extension", () => {
  assert.match(clipError(file("sach.epub")), /audio/);
  assert.match(clipError(file("voice")), /audio/, "a nameless file has no extension");
  assert.match(clipError(file("clip.wav.txt")), /audio/);
});

test("an oversized or empty file is refused before upload", () => {
  assert.match(clipError(file("big.wav", MAX_CLIP_BYTES + 1)), /25 MB/);
  assert.equal(clipError(file("ok.wav", MAX_CLIP_BYTES)), null, "the limit itself is allowed");
  assert.match(clipError(file("tiny.wav", 10)), /quá nhỏ/);
});

test("the name has to exist and stay short", () => {
  assert.match(nameError(""), /Đặt tên/);
  assert.match(nameError("   "), /Đặt tên/);
  assert.match(nameError(null), /Đặt tên/);
  assert.equal(nameError("Minh Anh"), null);
  assert.equal(nameError("a".repeat(40)), null, "40 characters is the limit, not one less");
  assert.match(nameError("a".repeat(41)), /40/);
});

test("durations and dates read like Vietnamese, not like floats", () => {
  assert.equal(formatSeconds(6.44), "6,4 s");
  assert.equal(formatSeconds(0), "0,0 s");
  assert.equal(formatSeconds(undefined), "0,0 s");
  assert.equal(formatCreated(0), "");
  const day = new Date(2025, 10, 9, 12, 0, 0).getTime() / 1000;
  assert.equal(formatCreated(day), "09/11/2025");
});

test("the list is sorted by label with Vietnamese collation", () => {
  const sorted = sortVoices([{ label: "Bình" }, { label: "An" }, { label: "Cường" }]);
  assert.deepEqual(sorted.map((v) => v.label), ["An", "Bình", "Cường"]);
  assert.deepEqual(sortVoices(null), []);
  const original = [{ label: "B" }, { label: "A" }];
  sortVoices(original);
  assert.deepEqual(original.map((v) => v.label), ["B", "A"], "sortVoices must not mutate");
});
