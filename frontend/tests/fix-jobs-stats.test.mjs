// The new-job form between two books, and statistics that stay deleted.
import test from "node:test";
import assert from "node:assert/strict";
import { installBrowser, json, load } from "./helpers/browser.mjs";

installBrowser();
const { changeBook, derivedOutput, seedForm } = await load("features/jobs/newJobForm.mjs");
const stats = await load("lib/readingStats.ts");

const initial = {
  engine: "", input: "", output: "", fromChapter: "", toChapter: "", description: "",
  resetCheckpoint: false, disableResume: false, precacheFrom: "", precacheTo: "",
};
const remembered = {
  ...initial, engine: "webai", input: "A.epub", output: "A.epub.translated.epub",
  fromChapter: "200", toChapter: "300", resetCheckpoint: true,
};

test("another book never inherits the last book's output file (H7)", () => {
  const form = seedForm(initial, remembered);
  assert.equal(form.output, "A.epub.translated.epub");
  const next = changeBook(form, "B.epub", remembered);
  assert.equal(next.output, "B.epub.translated.epub");
  assert.equal(next.engine, "webai");
  assert.deepEqual([next.fromChapter, next.toChapter, next.resetCheckpoint], ["", "", false]);
  // A hand-picked output belonged to the book it was typed for.
  assert.equal(changeBook({ ...form, output: "D:/x.epub" }, "B.epub", remembered).output, "B.epub.translated.epub");
});

test("what was typed on this visit survives choosing the book", () => {
  const form = { ...seedForm(initial, remembered), fromChapter: "5" };
  assert.equal(changeBook(form, "B.epub", remembered).fromChapter, "5");
});

test("a link to a book starts with that book's own range (M40)", () => {
  const plain = seedForm(initial, remembered, { input: "B.epub" });
  assert.deepEqual([plain.output, plain.fromChapter, plain.toChapter, plain.resetCheckpoint],
    [derivedOutput("B.epub"), "", "", false]);
  const from = seedForm(initial, remembered, { input: "B.epub", output: "out.epub", from: "12" });
  assert.deepEqual([from.output, from.fromChapter, from.toChapter], ["out.epub", "12", ""]);
});

test("cleared statistics are cleared on the server too (M43)", async () => {
  installBrowser();
  const sent = [];
  let up = true;
  globalThis.fetch = async (_url, init) => {
    if (!up) throw new TypeError("offline");
    sent.push(JSON.parse(init.body));
    return json({});
  };
  stats.recordReading({ path: "b", title: "B", seconds: 90, chapter: 1, totalChapters: 3 });
  await stats.pushReadingStats();
  assert.equal(Object.keys(sent.at(-1).days).length, 1);

  up = false;
  await stats.clearReadingStats();
  up = true;
  await stats.pushReadingStats();
  assert.deepEqual([sent.at(-1).days, sent.at(-1).books], [{}, {}]);

  // Without a request to delete, an empty device stays quiet.
  const count = sent.length;
  await stats.pushReadingStats();
  assert.equal(sent.length, count);
});
