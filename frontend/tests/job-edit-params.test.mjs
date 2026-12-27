// Editing a job: the form must send only what PATCH accepts — and all of it.
//
// The segment caps were once refused ("unsupported job properties") and dropped
// here; the server takes them now, and dropping them lost the edit silently.
import test from "node:test";
import assert from "node:assert/strict";

const { EDITABLE_KEYS, pickEditableParams } = await import("../src/features/jobs/editParams.mjs");

test("segment caps are saved, unknown parameters are not sent", () => {
  const params = {
    engine: "webai",
    input: "a.epub",
    output: "a.epub.translated.epub",
    from_chapter: 259,
    segment_max_chars: 500,
    segment_max_segments: 1,
    worker_pid: 42,
  };
  const payload = pickEditableParams(params);
  assert.deepEqual(Object.keys(payload).sort(), [
    "engine", "from_chapter", "input", "output", "segment_max_chars", "segment_max_segments",
  ]);
  assert.equal(payload.segment_max_chars, 500);
});

test("the pre-cache window is part of an edit", () => {
  const payload = pickEditableParams({
    tts_disk_cache: true,
    tts_voice: "Ngọc Huyền",
    tts_precache_from: 263,
    tts_precache_to: 280,
  });
  assert.deepEqual(payload, {
    tts_disk_cache: true,
    tts_voice: "Ngọc Huyền",
    tts_precache_from: 263,
    tts_precache_to: 280,
  });
});

test("every key the server accepts survives the filter", () => {
  for (const key of EDITABLE_KEYS) {
    assert.deepEqual(pickEditableParams({ [key]: "x" }), { [key]: "x" }, key);
  }
});

test("false and null values are kept, so a checkbox can be switched off", () => {
  const payload = pickEditableParams({
    tts_disk_cache: false,
    reset_checkpoint: false,
    to_chapter: null,
    model: null,
  });
  assert.deepEqual(payload, {
    tts_disk_cache: false,
    reset_checkpoint: false,
    to_chapter: null,
    model: null,
  });
});

test("an unknown property is dropped instead of failing the save", () => {
  const payload = pickEditableParams({ input: "a.epub", something_new: 1 });
  assert.deepEqual(payload, { input: "a.epub" });
});

test("empty and missing params give an empty payload", () => {
  assert.deepEqual(pickEditableParams(null), {});
  assert.deepEqual(pickEditableParams(undefined), {});
  assert.deepEqual(pickEditableParams({}), {});
});
