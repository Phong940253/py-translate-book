// On a phone with the Wi-Fi off, every library request fails. The downloaded
// books are still on disk and still readable, so the library must offer a way
// to open them instead of an error box (measured on the Android build: the
// grid was empty and the "Bản ngoại tuyến" dialog could only delete).
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const BOOK = {
  path: "F:/books/Offline Book.epub.translated.epub",
  name: "Offline Book",
  bytes: 3_900_000,
  files: 183,
  urls: [],
  complete: true,
  updatedAt: 1_700_000_000_000,
};

async function seed(page) {
  await page.addInitScript((book) => {
    localStorage.setItem("v2.offline.books", JSON.stringify([book]));
  }, BOOK);
  // Everything the library asks for is unreachable: this is what a phone does
  // when the network disappears, not a 500 (which would be a server bug).
  await page.route("**/api/**", (route) => route.abort("internetdisconnected"));
}

test("with the server unreachable the library lists the downloaded books", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await seed(page);

  await page.goto(`${baseUrl}library`);
  const shelf = page.getByTestId("offline-shelf");
  await shelf.waitFor({ timeout: 20000 });
  await shelf.getByText("Offline Book").waitFor({ timeout: 5000 });

  const read = shelf.getByRole("link", { name: "Đọc", exact: true });
  assert.match(await read.getAttribute("href"), /\/read\?path=.*Offline%20Book/);
});

test("the offline dialog can open a book, not only delete it", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await seed(page);

  await page.goto(`${baseUrl}library`);
  await page.getByTestId("offline-shelf").waitFor({ timeout: 20000 });
  await page.getByRole("button", { name: /Bản ngoại tuyến/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.waitFor({ timeout: 10000 });
  const read = dialog.getByRole("link", { name: /Đọc/ }).first();
  assert.match(await read.getAttribute("href"), /\/read\?path=/);
});
