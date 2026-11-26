import assert from "node:assert/strict";
import { test } from "node:test";

import { withBase, withLocalFonts } from "../src/lib/readerDoc.mjs";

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

const NEEDS_FONTS = '<!DOCTYPE html><html><head><link rel="stylesheet" href="/fonts/reader.css">'
  + '<link rel="stylesheet" href="/api/reader/res?ref=OEBPS/style.css"></head><body><p>x</p></body></html>';

test("in the app the fonts come from the app, not from the LAN base", () => {
  const out = withLocalFonts(withBase(NEEDS_FONTS, "http://192.168.1.96:5000"), "https://localhost");
  // The stylesheet must be https (mixed content on the https page is blocked,
  // which is what made the font picker dead on the phone).
  assert.ok(out.includes('href="https://localhost/fonts/reader.css"'), out);
  assert.ok(out.includes('<base href="http://192.168.1.96:5000/">'), out);
});

test("the book's own stylesheet still goes to the server", () => {
  const out = withLocalFonts(withBase(NEEDS_FONTS, "http://pc:5000"), "https://localhost");
  assert.ok(out.includes('href="/api/reader/res?ref=OEBPS/style.css"'), out);
});

test("the browser build rewrites a font URL to itself", () => {
  const out = withLocalFonts(withBase(NEEDS_FONTS, "http://pc:5000"), "http://pc:5000/");
  assert.ok(out.includes('href="http://pc:5000/fonts/reader.css"'), out);
});

test("no local origin means nothing to rewrite", () => {
  assert.equal(withLocalFonts(NEEDS_FONTS, ""), NEEDS_FONTS);
});
