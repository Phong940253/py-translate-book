// After a run of chapters is translated again, their audio is stale. Deleting
// them one row at a time in the cache panel is the slow path; the panel now
// takes an inclusive chapter range and asks the server once. This pins the
// wiring: the range the user typed is the range the request carries, and the
// rows inside it leave the list without a refetch.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const PARAGRAPHS = ["Đoạn một.", "Đoạn hai.", "Đoạn ba."];

/** Cached bundles the stub store reports (chapters 1..9). */
const CACHED = [1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => ({ n, cached: 3, bytes: 1024 * n }));

function scene(browser, t) {
  return browser.newContext({
    viewport: { width: 1100, height: 900 },
    serviceWorkers: "block",
  }).then(async (context) => {
    t.after(() => context.close());
    const page = await context.newPage();
    const calls = [];
    let cached = CACHED.slice();
    let lastDeleted = null;

    await page.route("**/api/reader/doc**", (route) =>
      route.fulfill({
        status: 200,
        contentType: "text/html",
        body: `<html><body class="rd"><h2>Chương 5</h2>${PARAGRAPHS.map((p) => `<p>${p}</p>`).join("")}</body></html>`,
      }),
    );
    await page.route("**/api/reader/meta**", (route) =>
      route.fulfill({
        json: { title: "Sách thử", author: "ai đó", total: 9, chapters: [], path: "test.epub" },
      }),
    );
    await page.route("**/api/reader/chapter**", (route) =>
      route.fulfill({
        json: {
          n: 5,
          title: "Chương 5",
          items: [
            { i: 0, type: "h2", text: "Chương 5" },
            ...PARAGRAPHS.map((text, index) => ({ i: index + 1, type: "p", text })),
          ],
          chars: 40,
        },
      }),
    );
    await page.route("**/api/tts/voices**", (route) =>
      route.fulfill({
        json: { state: "ready", default: "v1", voices: [{ id: "v1", label: "Giọng 1" }] },
      }),
    );
    await page.route("**/api/tts/cache/chapters**", (route) =>
      route.fulfill({ json: { voice: "v1", chapters: cached, disk: { files: 9, bytes: 46080 } } }),
    );
    await page.route("**/api/tts/cache/delete-range", (route) => {
      lastDeleted = route.request().postDataJSON();
      calls.push(lastDeleted);
      // The server is the one deleting rows: drop them here too, so a refetch
      // would agree with the local prune.
      cached = cached.filter((item) => item.n < lastDeleted.from || item.n > lastDeleted.to);
      route.fulfill({
        json: {
          voice: "v1",
          from: lastDeleted.from,
          to: lastDeleted.to,
          chapters: 3,
          bytes: 3072,
          disk: { files: 6, bytes: 41984 },
        },
      });
    });
    for (const pattern of [
      "**/api/reader/state**",
      "**/api/reader/annotations**",
      "**/api/reader/toc**",
      "**/api/reader/search**",
      "**/api/tts/cache/inspect**",
      "**/api/tts/cache/status**",
      "**/api/tts/chapter-audio**",
      "**/api/music**",
    ]) {
      await page.route(pattern, (route) => route.fulfill({ json: {} }));
    }

    await page.goto(`${baseUrl}read?path=test.epub&n=5`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector("iframe");
    await page.frameLocator("iframe").locator("p").first().waitFor({ state: "visible" });
    return { page, calls, getLastDeleted: () => lastDeleted };
  });
}

async function openCachePanel(page) {
  await page.getByLabel("Đọc aloud / TTS").first().click();
  await page.getByRole("button", { name: /Xem chapter đã cache/ }).click();
  await page.waitForTimeout(400);
  // The panel repeats the range block inside its own section; the last match is
  // the rendered one (the first is the locator's own ancestor).
  return page.locator("div", { hasText: "Xoá cache audio theo khoảng" }).last();
}

test("a chapter range is deleted with one request", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page, getLastDeleted } = await scene(browser, t);
  const block = await openCachePanel(page);

  const inputs = block.locator("input");
  assert.equal(await inputs.count(), 2);
  await inputs.nth(0).fill("3");
  await inputs.nth(1).fill("5");
  assert.match(await block.innerText(), /Trong khoảng: 3 chương đã cache\./);

  await block.getByRole("button", { name: /Xoá khoảng/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.waitFor();
  assert.match(await dialog.innerText(), /chương 3–5/);
  await dialog.getByRole("button", { name: /^Xoá khoảng$/ }).click();

  await page.waitForFunction(() => true);
  await page.waitForTimeout(400);
  assert.deepEqual(getLastDeleted(), { path: "test.epub", from: 3, to: 5, voice: "v1" });

  // Confirming in the (separate) confirm root dismisses the panel, so reopen it
  // to read the list the server hands back now.
  await page.getByLabel("Đọc aloud / TTS").first().click();
  await page.waitForTimeout(800);
  const listed = await page.locator("body").innerText();
  for (const gone of ["#3", "#4", "#5"]) {
    assert.ok(!listed.includes(gone), `${gone} should be gone from the cache list`);
  }
  assert.ok(listed.includes("#6"), "chapters outside the range stay cached");
});

test("the range follows the chapter being read and never leaves the book", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await scene(browser, t);
  const block = await openCachePanel(page);
  const inputs = block.locator("input");
  // Defaults follow the open chapter, so an empty range is the current one.
  assert.equal(await inputs.nth(0).inputValue(), "5");
  assert.equal(await inputs.nth(1).inputValue(), "5");
  // A number past the last chapter is clamped to the book, not sent as typed.
  await inputs.nth(1).fill("999");
  await inputs.nth(1).blur();
  assert.equal(await inputs.nth(1).inputValue(), "9");
});

test("each box keeps the number typed into it, even out of order", async (t) => {
  // The two fields used to be *displayed* min/max, so typing a smaller number
  // in "Đến chương" appeared in "Từ chương" instead (reported on web and app).
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const { page } = await scene(browser, t);
  const block = await openCachePanel(page);
  const inputs = block.locator("input");

  await inputs.nth(1).fill("2");
  await inputs.nth(1).blur();
  assert.equal(await inputs.nth(1).inputValue(), "2", "the 'đến' box kept its own value");
  assert.notEqual(await inputs.nth(0).inputValue(), "2", "the 'từ' box did not steal it");

  // The action still normalises a reversed range (server swaps it anyway).
  await block.getByRole("button", { name: /Xoá khoảng/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.waitFor();
  assert.match(await dialog.innerText(), /chương 2–5/);
});
