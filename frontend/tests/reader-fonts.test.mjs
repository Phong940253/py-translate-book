// The reader's font picker: six families, two of them shipped with the app.
import test from "node:test";
import assert from "node:assert/strict";
import { FONT_CHOICES, FONT_STACKS, fontStack, normalizeFamily } from "../src/features/reader/fonts.mjs";

test("every choice offered in the panel has a stack behind it", () => {
  assert.ok(FONT_CHOICES.length >= 4, "a picker with two options is what this replaces");
  for (const choice of FONT_CHOICES) {
    assert.equal(typeof choice.label, "string");
    assert.ok(choice.label.length > 0, `${choice.id} needs a label`);
    assert.ok(FONT_STACKS[choice.id], `${choice.id} is offered but has no font stack`);
    assert.ok(fontStack(choice.id).length > 0);
  }
  const ids = FONT_CHOICES.map((choice) => choice.id);
  assert.deepEqual(ids, [...new Set(ids)], "ids are unique");
});

test("the two shipped families are the ones the reader defaults to", () => {
  assert.match(fontStack("serif"), /^"Literata"/);
  assert.match(fontStack("sans"), /^"Be Vietnam Pro"/);
  const bundled = FONT_CHOICES.filter((choice) => choice.bundled).map((choice) => choice.id);
  assert.deepEqual(bundled, ["serif", "sans"]);
});

test("a stored family the app no longer knows falls back instead of emptying the stack", () => {
  // A value from an older build (or a hand-edited localStorage) must never reach
  // `--rd-fam` as an empty font-family list: the chapter would render in the
  // browser default and look like the setting stopped working.
  for (const value of [undefined, null, "", "comic-sans", 42, {}, "Serif"]) {
    assert.equal(normalizeFamily(value), "serif");
    assert.ok(fontStack(value).includes("Literata"));
  }
  assert.equal(normalizeFamily("georgia"), "georgia");
  // Object.hasOwn, not `"toString" in FONT_STACKS`: an inherited key would pass a
  // prototype lookup and hand a function to the CSS.
  assert.equal(normalizeFamily("toString"), "serif");
  assert.equal(normalizeFamily("__proto__"), "serif");
});

test("each stack ends in a generic family so a missing face still renders", () => {
  for (const [id, stack] of Object.entries(FONT_STACKS)) {
    assert.match(stack, /(sans-serif|serif)$/, `${id} must end in a generic family`);
  }
});
