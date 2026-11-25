import assert from "node:assert/strict";
import { test } from "node:test";

import { withBase } from "../src/lib/readerDoc.mjs";

const DOC = '<!DOCTYPE html><html><head><meta charset="utf-8"><link rel="stylesheet" href="/fonts/reader.css"></head><body><p>x</p></body></html>';

test("the same-origin build keeps its document untouched", () => {
  assert.equal(withBase(DOC, ""), DOC);
});

test("a document served from another origin gets a base for its stylesheet", () => {
  const out = withBase(DOC, "http://192.168.1.96:5000");
  assert.ok(out.includes('<base href="http://192.168.1.96:5000/">'), out.slice(0, 160));
  // base has to come before the stylesheet, or the CSS still resolves locally
  assert.ok(out.indexOf("<base") < out.indexOf("reader.css"));
});

test("a trailing slash on the origin does not double up", () => {
  assert.ok(withBase(DOC, "https://pc.local:5000/").includes('<base href="https://pc.local:5000/">'));
});

test("an origin-less fragment still gets the base", () => {
  const out = withBase("<p>hi</p>", "http://pc:5000");
  assert.ok(out.startsWith('<base href="http://pc:5000/">'));
});

test("a document that already names one is left alone", () => {
  const html = '<html><head><base href="http://pc:5000/"></head><body></body></html>';
  assert.equal(withBase(html, "http://other:5000"), html);
});
