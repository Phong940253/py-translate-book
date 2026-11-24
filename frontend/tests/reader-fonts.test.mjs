// The reader's font picker: many families, most of them shipped with the app.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import {
  DEFAULT_FAMILY,
  FONT_CHOICES,
  FONT_GROUPS,
  FONT_STACKS,
  fontStack,
  normalizeFamily,
} from "../src/features/reader/fonts.mjs";

const shellCss = await readFile(new URL("../src/fonts.css", import.meta.url), "utf8");
const readerCss = await readFile(new URL("../public/fonts/reader.css", import.meta.url), "utf8");

/** `@font-face` families declared in a stylesheet. */
function declaredFamilies(css) {
  return new Set([...css.matchAll(/@font-face\s*\{[^}]*?font-family:\s*"?([^";}]+)"?/g)].map((m) => m[1].trim()));
}

test("every choice offered in the panel has a stack behind it", () => {
  assert.ok(FONT_CHOICES.length >= 20, `only ${FONT_CHOICES.length} faces offered`);
  for (const choice of FONT_CHOICES) {
    assert.equal(typeof choice.label, "string");
    assert.ok(choice.label.length > 0, `${choice.id} needs a label`);
    assert.ok(FONT_STACKS[choice.id], `${choice.id} is offered but has no font stack`);
    assert.ok(fontStack(choice.id).length > 0);
    assert.ok(FONT_GROUPS.includes(choice.group), `${choice.id} has an unknown group`);
  }
  const ids = FONT_CHOICES.map((choice) => choice.id);
  assert.deepEqual(ids, [...new Set(ids)], "ids are unique");
});

test("every bundled family is declared in both stylesheets", async () => {
  // @font-face does not cross a document boundary: the chapter document links
  // its own sheet, and a family offered in the picker but missing there renders
  // in the fallback with no error anywhere. The picker's preview tile would
  // still look right, which is exactly how this goes unnoticed.
  const shell = declaredFamilies(shellCss);
  const reader = declaredFamilies(readerCss);
  const bundled = FONT_CHOICES.filter((choice) => choice.bundled);
  for (const choice of bundled) {
    const family = fontStack(choice.id).split(",")[0].replace(/"/g, "").trim();
    assert.ok(shell.has(family), `${family} (${choice.id}) is not declared in fonts.css`);
    assert.ok(reader.has(family), `${family} (${choice.id}) is not declared in reader.css`);
  }
  // The other direction too: a face nobody can pick is dead weight in the build.
  const offered = new Set(bundled.map((choice) => fontStack(choice.id).split(",")[0].replace(/"/g, "").trim()));
  for (const family of shell) {
    assert.ok(offered.has(family), `${family} ships but no tile offers it`);
  }
});

test("the shipped faces carry a Vietnamese subset", async () => {
  // A face without `ế ộ ữ` borrows those glyphs from another font, so a page of
  // Vietnamese prose renders with mismatched diacritics — worse than no choice.
  const vietnamese = (css) => (css.match(/unicode-range:\s*U\+0102-0103/g) || []).length;
  assert.ok(vietnamese(shellCss) >= FONT_CHOICES.filter((c) => c.bundled).length);
  assert.equal(vietnamese(readerCss), vietnamese(shellCss), "both copies declare the same faces");
});

test("the app's reading face is the default, and the old ids keep their look", () => {
  assert.equal(DEFAULT_FAMILY, "literata");
  assert.match(fontStack(DEFAULT_FAMILY), /^"Literata"/);
  assert.match(fontStack("bevietnam"), /^"Be Vietnam Pro"/);
  // Settings saved by the two-choice picker must not fall back to a system face.
  assert.match(fontStack("serif"), /^"Literata"/);
  assert.match(fontStack("sans"), /^"Be Vietnam Pro"/);
  // Bundled before system: these are the faces the app controls end to end.
  const bundled = FONT_CHOICES.filter((choice) => choice.bundled).length;
  assert.ok(bundled >= 25, `only ${bundled} bundled faces`);
});

test("a stored family the app no longer knows falls back instead of emptying the stack", () => {
  for (const value of [undefined, null, "", "comic-sans", 42, {}, "Serif"]) {
    assert.equal(normalizeFamily(value), "literata");
    assert.ok(fontStack(value).includes("Literata"));
  }
  assert.equal(normalizeFamily("georgia"), "georgia");
  // Object.hasOwn, not `"x" in FONT_STACKS`: an inherited key would pass a
  // prototype lookup and hand a function to the CSS.
  assert.equal(normalizeFamily("toString"), "literata");
  assert.equal(normalizeFamily("__proto__"), "literata");
});

test("each stack ends in a generic family so a missing face still renders", () => {
  for (const [id, stack] of Object.entries(FONT_STACKS)) {
    assert.match(stack, /(sans-serif|serif|monospace)$/, `${id} must end in a generic family`);
  }
});
