// Editing a job: the form must send only what PATCH accepts.
//
// Reported: saving an edit failed with "unsupported job properties:
// segment_max_chars, segment_max_segments" — the editor starts from the job's
// own params, and those caps are set at creation time.
import test from "node:test";
import assert from "node:assert/strict";

const { EDITABLE_KEYS, pickEditableParams } = await import("../src/features/jobs/editParams.mjs");

test("a job's segment caps never reach PATCH", () => {
  const params = {
    engine: "webai",
    input: "a.epub",
    output: "a.epub.translated.epub",
    from_chapter: 259,
    segment_max_chars: 500,
    segment_max_segments: 1,
  };
  const payload = pickEditableParams(params);
  assert.deepEqual(Object.keys(payload).sort(), [
    "engine", "from_chapter", "input", "output",
  ]);
  assert.equal(payload.segment_max_chars, undefined);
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
