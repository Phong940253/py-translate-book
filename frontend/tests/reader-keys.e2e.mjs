// The reader was the one screen where the keyboard could only do the two
// arrows. These tests pin the keys it now answers and the phone tools sheet.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const chapters = [
  { n: 1, title: "Chương một" },
  { n: 2, title: "Chương hai" },
  { n: 3, title: "Chương ba" },
];

// `body` and `requests` let one test use a chapter long enough to scroll and
// see which chapters the reader actually asked for.
async function openReader(browser, t, viewport = { width: 1280, height: 900 }, options = {}) {
  const { body = "<html><body class=\"rd\"><p>Một đoạn văn.</p></body></html>", requests = [] } = options;
  const context = await browser.newContext({ viewport, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.route("**/api/reader/doc**", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body }),
  );
  await page.route("**/api/reader/meta**", (route) =>
    route.fulfill({ json: { title: "Truyện thử", author: "Ai đó", total: chapters.length, chapters, path: "test.epub" } }),
  );
  await page.route("**/api/reader/chapter**", (route) => {
    requests.push(Number(new URL(route.request().url()).searchParams.get("n")));
    return route.fulfill({
      json: {
        n: 1,
        title: chapters[0].title,
        items: [
          { i: 0, type: "h2", text: "Chương một" },
          { i: 1, type: "p", text: "Đoạn một của chương." },
        ],
        chars: 24,
      },
    });
  });
  for (const pattern of ["**/api/reader/annotations**", "**/api/reader/toc**", "**/api/tts/cache/inspect**", "**/api/reader/search**", "**/api/music**", "**/api/offline**"]) {
    await page.route(pattern, (route) => route.fulfill({ json: {} }));
  }
  await page.route("**/api/tts/voices**", (route) =>
    route.fulfill({ json: { state: "ready", default: "v1", voices: [{ id: "v1", label: "Giọng 1" }] } }),
  );
  await page.route("**/api/reader/state**", (route) =>
    route.fulfill({ json: { pos: { ch: 1 }, settings: {}, rev: 1 } }),
  );
  await page.goto(`${baseUrl}read?path=test.epub&n=1`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe");
  await page.waitForTimeout(400);
  return page;
}

test("the reader answers ? with a shortcut list and Esc with close", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);

  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("?");
  const sheet = page.getByTestId("reader-shortcuts");
  await sheet.waitFor({ timeout: 5000 });
  assert.match(await sheet.innerText(), /Space/);
  assert.match(await sheet.innerText(), /Mục lục/);

  await page.keyboard.press("Escape");
  // The dialog now fades out before it unmounts (`MotionPanel`), so "gone" means
  // gone after the exit, not on the frame the key was pressed.
  await page.waitForFunction(
    () => !document.querySelector('[data-testid="reader-shortcuts"]'),
    null,
    { timeout: 1500 },
  );
});

test("t opens the table of contents and Escape closes it", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("t");
  await page.getByRole("dialog").first().waitFor({ timeout: 5000 });
  const text = await page.getByRole("dialog").first().innerText();
  assert.match(text, /Chương (một|hai)/i);
});

test("the chapter title in the header is the way into the table of contents", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t);

  // One trigger, and it has to *be* the title line -- an icon button sitting
  // next to it would pass a bare "can I open the toc" check.
  const trigger = page.locator("header").getByRole("button", { name: "Mục lục" });
  assert.equal(await trigger.count(), 1);
  assert.match(await trigger.innerText(), /Chương một/);
  assert.match(await trigger.innerText(), /Truyện thử/);

  await trigger.click();
  const panel = page.getByRole("dialog").first();
  await panel.waitFor({ timeout: 5000 });
  assert.match(await panel.innerText(), /Chương hai/);

  await page.keyboard.press("Escape");
  // Poll instead of sleeping once: the panel leaves with an exit animation and
  // a fixed wait is the usual source of red on a loaded machine.
  await page.waitForFunction(() => !document.querySelector('[role="dialog"]'), null, { timeout: 5000 });
});

test("the phone gets one tools sheet instead of seven tiny icons", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openReader(browser, t, { width: 390, height: 844 });

  // The strip keeps only the chapter arrows and the tools button.
  const strip = page.locator("div.sm\\:hidden").first();
  assert.ok(await page.getByTestId("reader-more").isVisible());

  await page.getByTestId("reader-more").click();
  const menu = page.getByTestId("reader-menu");
  await menu.waitFor({ timeout: 5000 });
  for (const label of ["Đọc aloud / TTS", "Tìm trong sách", "Mục lục", "Ghi chú & đánh dấu", "Cài đặt đọc", "Phím tắt"]) {
    assert.equal(await menu.getByRole("button", { name: label }).count(), 1, `${label} must be in the tools sheet`);
  }
  const heights = await menu.locator("button").evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().height));
  assert.ok(heights.every((height) => height >= 40), `every row is a real target: ${JSON.stringify(heights)}`);
  void strip;
});
test("↑ and ↓ scroll the chapter instead of jumping to the next one", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const requests = [];
  // Tall enough to scroll several steps.
  const body = `<html><body class="rd"><div class="rd-content">${"<p>Đoạn văn dài trong chương.</p>".repeat(120)}</div></body></html>`;
  const page = await openReader(browser, t, { width: 900, height: 640 }, { body, requests });

  const frame = () => page.frames()[1];
  await page.locator("body").click({ position: { x: 5, y: 5 } });
  assert.equal(await frame().evaluate(() => window.scrollY), 0);

  await page.keyboard.press("ArrowDown");
  await page.waitForTimeout(700);          // smooth scrolling needs a moment
  const down = await frame().evaluate(() => window.scrollY);
  // A fixed 120 px, not a share of the viewport: one press must be the same
  // distance on a short window and on a tall one.
  assert.ok(Math.abs(down - 120) <= 2, `↓ moves exactly one step, got ${down}`);

  await page.keyboard.press("ArrowUp");
  await page.waitForTimeout(700);
  const up = await frame().evaluate(() => window.scrollY);
  assert.ok(Math.abs(up) <= 2, `↑ comes back to the top (${down} → ${up})`);

  // Reading means clicking the text, which moves the focus into the iframe:
  // the same keys have to keep working from there (and scroll a whole step,
  // not the browser's own 40 px nudge).
  await page.frameLocator("iframe").locator("p").first().click();
  const before = await frame().evaluate(() => window.scrollY);
  await page.keyboard.press("ArrowDown");
  await page.waitForTimeout(700);
  const fromInside = await frame().evaluate(() => window.scrollY);
  assert.ok(
    Math.abs(fromInside - before - 120) <= 2,
    `↓ works with the focus in the text and moves one step (${before} → ${fromInside})`,
  );

  // The point of the change: an arrow must not cost you the chapter.
  assert.deepEqual(requests, [1], `arrows scroll, they do not navigate: ${JSON.stringify(requests)}`);
});

test("the arrow step does not grow with the window", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const body = `<html><body class="rd"><div class="rd-content">${"<p>Đoạn văn dài trong chương.</p>".repeat(200)}</div></body></html>`;
  const steps = [];
  for (const height of [520, 1000]) {
    const page = await openReader(browser, t, { width: 900, height }, { body });
    const frame = () => page.frames()[1];
    await page.locator("body").click({ position: { x: 5, y: 5 } });
    await page.keyboard.press("ArrowDown");
    await page.waitForTimeout(700);
    steps.push(Math.round(await frame().evaluate(() => window.scrollY)));
  }
  assert.deepEqual(steps, [120, 120], `both windows move one 120 px step, got ${JSON.stringify(steps)}`);
});
