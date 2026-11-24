// The reader offers six typefaces, two of them shipped with the app.
//
// The interesting failure mode is not "the button does nothing": it is the
// chapter iframe rendering in Cambria while the picker says Literata, because
// @font-face does not cross documents and `--rd-fam` silently falls through to
// the next family in the stack. So these tests look at the *computed font of the
// paragraph* and at whether the face actually resolved inside the iframe.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

async function openChapter(page) {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  const path = await page.evaluate(async () => {
    const response = await fetch("/api/library/items");
    const data = await response.json();
    for (const item of data.items || []) {
      const entry = item.preferred;
      if (entry && entry.kind === "translated" && entry.path) return entry.path;
    }
    return null;
  });
  if (!path) return false;
  await page.goto(`${baseUrl}read?path=${encodeURIComponent(path)}&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe", { timeout: 20000 });
  await page.waitForFunction(() => {
    const frame = document.querySelector("iframe");
    return Boolean(frame?.contentDocument?.querySelector(".rd-content p"));
  }, { timeout: 20000 });
  return true;
}

/** What the reader actually painted: the paragraph's resolved family. */
function paragraphFont(page) {
  return page.evaluate(() => {
    const doc = document.querySelector("iframe").contentDocument;
    const para = doc.querySelector(".rd-content p");
    return {
      family: doc.defaultView.getComputedStyle(para).fontFamily,
      variable: doc.documentElement.style.getPropertyValue("--rd-fam"),
    };
  });
}

/**
 * Choose a face the way a reader does: open the reading panel, tap the tile.
 *
 * The panel is a Radix dialog that animates in and re-renders on every settings
 * write, so a locator resolved before the animation settles can be detached
 * mid-click; reopening when the tile is not on screen keeps this a real click
 * instead of a synthetic dispatch.
 */
async function pickFont(page, id) {
  // Start from "no panel": a closing panel keeps its subtree mounted for the
  // exit animation, so clicking a tile found there hits a detached node.
  await page.waitForFunction(() => !document.querySelector('[role="dialog"]'), { timeout: 10000 });
  await page.getByRole("button", { name: /Cài đặt|Giao diện/ }).first().click();
  const tile = page.locator(`[data-font="${id}"]`);
  await tile.waitFor({ state: "visible", timeout: 10000 });
  await page.waitForTimeout(300);
  await tile.click({ timeout: 10000 });
  await page.waitForTimeout(400);
  await page.keyboard.press("Escape");
}

test("the typeface picker changes the font the chapter is drawn in", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();

  if (!(await openChapter(page))) {
    t.skip("no translated book on this server");
    return;
  }

  const initial = await paragraphFont(page);
  assert.match(initial.family, /Literata/, `default reading face is Literata, got ${initial.family}`);

  // The shipped faces are declared inside the iframe document (/fonts/reader.css):
  // if the reader only declared them in the parent, fonts.load() would hand back
  // an empty list and the paragraph above would be Cambria.
  const loaded = await page.evaluate(async () => {
    const doc = document.querySelector("iframe").contentDocument;
    const faces = await doc.fonts.load('16px "Literata"', "Ếộữ");
    return faces.map((face) => `${face.family}:${face.status}`);
  });
  assert.deepEqual(loaded, ["Literata:loaded"], "the chapter document must declare its own @font-face");

  await pickFont(page, "bevietnam");
  const sans = await paragraphFont(page);
  assert.match(sans.family, /Be Vietnam Pro/, `picking the sans face must reach the chapter, got ${sans.family}`);

  // A system stack keeps working without any download: it is the escape hatch
  // when a phone dislikes the bundled faces.
  await pickFont(page, "georgia");
  const georgia = await paragraphFont(page);
  assert.match(georgia.family, /Georgia/);
  assert.doesNotMatch(georgia.family, /Literata/);

  // Reload: the choice is remembered and still applied to the iframe.
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => {
    const frame = document.querySelector("iframe");
    return Boolean(frame?.contentDocument?.querySelector(".rd-content p"));
  }, { timeout: 20000 });
  const kept = await paragraphFont(page);
  assert.match(kept.family, /Georgia/, "the picker's choice survives a reload");
});

test("a family the build no longer knows falls back to the reading face", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();

  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.evaluate(() => {
    const raw = localStorage.getItem("v2.reader.settings");
    const settings = raw ? JSON.parse(raw) : {};
    localStorage.setItem("v2.reader.settings", JSON.stringify({ ...settings, family: "comic-sans" }));
  });

  if (!(await openChapter(page))) {
    t.skip("no translated book on this server");
    return;
  }

  const font = await paragraphFont(page);
  assert.match(font.family, /Literata/, `unknown family must not empty --rd-fam, got ${font.variable}`);
});
