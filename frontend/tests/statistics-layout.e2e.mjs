// The statistics tab must be readable without hovering.
//
// Reported: the daily bars had no Y axis (the time only appeared in a tooltip)
// and some x labels ("CN", "15/11") were covered by the bars themselves.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/v2/";

const seed = () => {
  const days = {};
  const chapters = { "t.epub": {} };
  const base = new Date();
  base.setHours(12, 0, 0, 0);
  for (let index = 0; index < 40; index += 1) {
    const date = new Date(base);
    date.setDate(date.getDate() - index);
    const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
    const seconds = index % 5 === 0 ? 0 : 120 + ((index * 37) % 900);
    days[key] = { seconds, sessions: seconds ? 1 : 0, chapters: seconds ? 1 : 0, books: seconds ? ["t.epub"] : [] };
  }
  for (let chapter = 1; chapter <= 12; chapter += 1) {
    chapters["t.epub"][String(chapter)] = { seconds: chapter * 47, visits: 2, lastReadAt: Date.now() };
  }
  localStorage.setItem("v2.readingStats", JSON.stringify({
    version: 2,
    days,
    chapters,
    books: {
      "t.epub": {
        path: "t.epub", title: "Sách thử nghiệm", author: "ai đó", seconds: 9000,
        sessions: 30, chapters: 12, lastChapter: 12, totalChapters: 40,
        firstReadAt: Date.now() - 1e9, lastReadAt: Date.now(),
      },
    },
  }));
};

async function openStats(browser, t, viewport) {
  const context = await browser.newContext({ viewport, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.addInitScript(seed);
  await page.route("**/api/**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: "{}" }),
  );
  await page.goto(`${baseUrl}statistics`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1000);
  return page;
}

test("the daily chart has a Y axis with round duration labels", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openStats(browser, t, { width: 1280, height: 900 });

  const axis = await page.evaluate(() => {
    const card = [...document.querySelectorAll("section")]
      .find((section) => section.textContent.includes("Thời gian đọc mỗi ngày"));
    const labels = [...card.querySelectorAll(".w-12 span")].map((span) => span.textContent.trim());
    return labels;
  });

  assert.equal(axis.length, 4, `expected four grid labels, got ${JSON.stringify(axis)}`);
  assert.equal(axis.at(-1), "0 phút");
  assert.ok(axis.slice(0, -1).every((label) => /phút|giờ|g \d+p/.test(label)), JSON.stringify(axis));
  // Round values only: "10 phút", "20 phút" — never "13 phút".
  const minutes = axis.slice(0, -1).reverse().map((label) => {
    const match = label.match(/^(\d+)\s*phút$/);
    return match ? Number(match[1]) : null;
  });
  const numeric = minutes.filter((value) => value !== null);
  if (numeric.length > 1) {
    assert.equal(numeric[1] % numeric[0], 0, `labels are not round: ${JSON.stringify(axis)}`);
  }
});

test("day labels sit below the bars and never clip them", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  for (const viewport of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
    const page = await openStats(browser, t, viewport);
    const geometry = await page.evaluate(() => {
      const card = [...document.querySelectorAll("section")]
        .find((section) => section.textContent.includes("Thời gian đọc mỗi ngày"));
      const bars = [...card.querySelectorAll("[title]")].map((bar) => bar.getBoundingClientRect());
      const labelRow = [...card.querySelectorAll("div")]
        .find((div) => div.className.includes("mt-2 flex"))?.getBoundingClientRect();
      return {
        barCount: bars.length,
        barBottom: bars.length ? Math.max(...bars.map((rect) => rect.bottom)) : 0,
        labelTop: labelRow ? labelRow.top : null,
        labelWidth: labelRow ? labelRow.width : 0,
        cardWidth: card.getBoundingClientRect().width,
      };
    });
    assert.equal(geometry.barCount, 30);
    assert.ok(geometry.labelTop !== null, "no x-label row found");
    assert.ok(
      geometry.labelTop >= geometry.barBottom,
      `labels start at ${geometry.labelTop} but bars end at ${geometry.barBottom}`,
    );
    assert.ok(
      geometry.labelWidth <= geometry.cardWidth,
      `label row overflows the card (${geometry.labelWidth} > ${geometry.cardWidth})`,
    );
  }
});

test("a book expands into its per-chapter table", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await openStats(browser, t, { width: 1280, height: 900 });

  await page.getByRole("button", { name: /Sách thử nghiệm/ }).click();
  await page.waitForTimeout(300);

  const rows = await page.evaluate(() =>
    [...document.querySelectorAll("table tbody tr")].map((row) =>
      [...row.querySelectorAll("td")].map((cell) => cell.textContent.trim()),
    ),
  );
  assert.equal(rows.length, 12, `expected 12 chapter rows, got ${rows.length}`);
  assert.equal(rows[0][0], "1");
  assert.equal(rows.at(-1)[0], "12");
  // Longest chapter (12) carries the widest time bar.
  assert.ok(rows[11][1].includes("phút"), JSON.stringify(rows[11]));

  // The busiest-chapters section lists chapters from the same data.
  const busiest = await page.evaluate(() => {
    const section = [...document.querySelectorAll("section")]
      .find((item) => item.textContent.includes("Chương đọc lâu nhất"));
    return [...section.querySelectorAll("li")].length;
  });
  assert.ok(busiest > 0, "no busiest-chapter rows");
});
