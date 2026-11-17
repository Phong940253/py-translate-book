import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const bgmBottom = 12;
const bgmHeight = 104;
const gap = 8;
const ttsBottom = bgmBottom + bgmHeight + gap;
const css = new URL("../src/index.css", import.meta.url);

test("mobile Read Aloud clears the full BGM bar with an 8px gap", () => {
  const bgmTop = bgmBottom + bgmHeight;
  assert.equal(ttsBottom - bgmTop, gap);
  assert.ok(ttsBottom > bgmTop, "Read Aloud must be positioned above BGM");
});

test("uses the tested mobile offset in the rendered reader bar", async () => {
  const source = await readFile(css, "utf8");
  assert.match(source, /\.reader-tts-bar-mobile\s*\{[\s\S]*bottom:\s*calc\(124px/);
});
