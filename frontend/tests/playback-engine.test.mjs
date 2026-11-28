/* One engine at a time, decided in milliseconds.
 *
 * The rule these tests pin is the one a user hears as "two people reading": the
 * page's `<audio>` and the Android service must never both be playing, and a
 * `blob:` URL (offline pack, sentence stream) can only be the page's. It used to
 * be spelled inline in `playBundle`, where only a phone and a slow e2e could
 * catch a mistake.
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { planPlayback } from "../src/features/reader/audio/playEngine.mjs";

test("a bundle on the phone is played by the service", () => {
  const plan = planPlayback({ hasNative: true, src: undefined });
  assert.equal(plan.engine, "native");
  assert.equal(plan.stopElement, true, "the page's element must be paused first");
  assert.equal(plan.stopNative, false);
});

test("an offline pack (http) is also played by the service", () => {
  const plan = planPlayback({ hasNative: true, src: "http://192.168.1.96:5000/api/x" });
  assert.equal(plan.engine, "native");
});

test("a blob can only be played by the page, and must stop the service", () => {
  const plan = planPlayback({ hasNative: true, src: "blob:https://localhost/abc" });
  assert.equal(plan.engine, "element");
  assert.equal(plan.stopNative, true, "otherwise both keep talking");
  assert.equal(plan.stopElement, true);
});

test("in a browser the page always plays, and there is no service to stop", () => {
  const plan = planPlayback({ hasNative: false, src: undefined });
  assert.equal(plan.engine, "element");
  assert.equal(plan.stopNative, true, "a no-op call, but it must be requested");
});

test("a null src is not mistaken for a blob", () => {
  const plan = planPlayback({ hasNative: true, src: null });
  assert.equal(plan.engine, "native");
});
