// Music page: user-made playlists and the sleep-timer picker.
//
// Reported: the fixed mood presets ("Mọi mood / Tập trung / Ngủ / Hành động")
// were useless and there was no way to build a playlist; the sleep timer looked
// identical whether 15, 30 or 60 minutes was armed.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const TRACKS = [
  { id: "t1", title: "Bài một", artist: "Ca sĩ A", duration: 120, source_url: null, added_at: 1, size: 1, url: "/api/music/file/t1", favorite: true, moods: ["Thư giãn"] },
  { id: "t2", title: "Bài hai", artist: "Ca sĩ B", duration: 60, source_url: null, added_at: 2, size: 1, url: "/api/music/file/t2", favorite: false, moods: [] },
];

async function openMusic(browser, t) {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 900 },
    serviceWorkers: "block",
  });
  t.after(() => context.close());
  const page = await context.newPage();
  const patches = [];

  await page.route("**/api/music", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ tracks: TRACKS, import: null }),
    }),
  );
  await page.route("**/api/music/*", async (route) => {
    const url = route.request().url();
    const method = route.request().method();
    if (method === "PATCH") {
      patches.push(JSON.parse(route.request().postData() || "{}"));
    }
    if (url.includes("/file/")) {
      return route.fulfill({ status: 204, body: "" });
    }
    // Echo the patched track so react-query keeps a sane cache.
    const body = { ok: true };
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
  await page.route("**/api/library**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: '{"groups":[],"stats":{},"locale":"vi"}' }),
  );
  await page.route("**/api/reader/**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: "{}" }),
  );

  await page.goto(`${baseUrl}music`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(800);
  return { page, patches };
}

test("the playlist picker lists the user's own names, not fixed moods", async (t) => {
  const browser = await chromium.launch({ headless: true, args: ["--mute-audio"] });
  t.after(() => browser.close());
  const { page } = await openMusic(browser, t);

  const options = await page.evaluate(() =>
    [...document.querySelectorAll('select[aria-label="Playlist"] option')].map((option) => option.textContent.trim()),
  );
  assert.ok(options.some((label) => label.startsWith("Tất cả")), JSON.stringify(options));
  assert.ok(options.some((label) => label.startsWith("Yêu thích")), JSON.stringify(options));
  assert.ok(options.some((label) => label.startsWith("Thư giãn")), JSON.stringify(options));
  for (const legacy of ["Tập trung", "Hành động", "Mọi mood", "Ngủ"]) {
    assert.ok(!options.some((label) => label.startsWith(legacy)), `legacy preset still shown: ${legacy}`);
  }
});

test("filtering by a playlist narrows the track list", async (t) => {
  const browser = await chromium.launch({ headless: true, args: ["--mute-audio"] });
  t.after(() => browser.close());
  const { page } = await openMusic(browser, t);

  const count = async () => page.evaluate(() =>
    [...document.querySelectorAll("li")].filter((item) => item.textContent.includes("Bài ")).length,
  );
  assert.equal(await count(), 2);
  await page.selectOption('select[aria-label="Playlist"]', "Thư giãn");
  await page.waitForTimeout(200);
  assert.equal(await count(), 1);
  await page.selectOption('select[aria-label="Playlist"]', "favorites");
  await page.waitForTimeout(200);
  assert.equal(await count(), 1, "favourites playlist must keep only the favourite");
});

test("a new playlist can be created and assigned to a track", async (t) => {
  const browser = await chromium.launch({ headless: true, args: ["--mute-audio"] });
  t.after(() => browser.close());
  const { page, patches } = await openMusic(browser, t);

  // Naming a playlist happens in the app's own dialog now.
  await page.getByRole("button", { name: /Playlist$/ }).click();
  const prompt = page.getByTestId("prompt-dialog");
  await prompt.waitFor({ timeout: 5000 });
  await prompt.getByRole("textbox").fill("Chủ nhật");
  await prompt.getByRole("button", { name: /Tạo/ }).click();
  await page.waitForTimeout(300);

  const options = await page.evaluate(() =>
    [...document.querySelectorAll('select[aria-label="Playlist"] option')].map((option) => option.textContent.trim()),
  );
  assert.ok(options.some((label) => label.startsWith("Chủ nhật")), JSON.stringify(options));
  // The new playlist becomes the active filter.
  assert.equal(await page.inputValue('select[aria-label="Playlist"]'), "Chủ nhật");

  await page.selectOption('select[aria-label="Playlist"]', "all");
  await page.getByRole("button", { name: "Playlist của Bài hai" }).click();
  await page.getByRole("menuitemcheckbox", { name: /Chủ nhật/ }).click();
  await page.waitForTimeout(300);
  assert.ok(
    patches.some((patch) => (patch.moods || []).includes("Chủ nhật")),
    `no PATCH added the playlist: ${JSON.stringify(patches)}`,
  );

  // A reload keeps the locally created name.
  const stored = await page.evaluate(() => localStorage.getItem("v2.musicPlaylistNames"));
  assert.ok(stored && stored.includes("Chủ nhật"), stored || "nothing stored");
});

test("the sleep timer shows the armed duration, and every option differs", async (t) => {
  const browser = await chromium.launch({ headless: true, args: ["--mute-audio", "--autoplay-policy=no-user-gesture-required"] });
  t.after(() => browser.close());
  const { page } = await openMusic(browser, t);

  await page.getByRole("button", { name: "Phát", exact: true }).first().click();
  await page.waitForTimeout(500);

  const timer = page.getByRole("button", { name: /Hẹn giờ ngủ/ }).first();
  await timer.click();
  const labels = await page.evaluate(() =>
    [...document.querySelectorAll('[role="menuitemradio"]')].map((item) => item.textContent.trim()),
  );
  assert.ok(labels.includes("30 phút"), JSON.stringify(labels));
  assert.ok(labels.includes("60 phút"), JSON.stringify(labels));
  assert.ok(labels.some((label) => label.includes("Tắt hẹn giờ")), JSON.stringify(labels));

  await page.getByRole("menuitemradio", { name: "30 phút" }).click();
  await page.waitForTimeout(200);
  const armed = await page.evaluate(() =>
    [...document.querySelectorAll("button")].map((button) => button.textContent.trim()).filter(Boolean),
  );
  assert.ok(armed.includes("30p"), `armed label missing: ${JSON.stringify(armed)}`);
});
