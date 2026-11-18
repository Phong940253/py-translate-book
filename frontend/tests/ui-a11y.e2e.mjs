// Two things the audit in docs/ui-ux-proposals.md found, pinned so they cannot
// come back: every page reachable on a phone, and every visible text run
// readable in every theme.
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const jobsPayload = {
  jobs: [
    {
      id: "aaa111",
      created_at: 1700000000,
      status: "interrupted",
      output_exists: true,
      params: { input: "F:/books/Một.epub", output: "F:/books/Một-dich.epub", description: "bản dịch" },
      progress: { total_chapters: 100, last_completed: 42 },
      result: null,
      error: null,
      stop_requested: false,
    },
    {
      id: "bbb222",
      created_at: 1700000500,
      status: "done",
      output_exists: true,
      params: { input: "F:/books/Hai.epub", output: "F:/books/Hai-dich.epub", description: "" },
      progress: { total_chapters: 20, last_completed: 20 },
      result: null,
      error: null,
      stop_requested: false,
    },
  ],
};

async function mockApi(page) {
  await page.route("**/api/jobs", (route) => route.fulfill({ json: jobsPayload }));
  await page.route("**/api/jobs/*/chapters", (route) => route.fulfill({ json: { chapters: [], total: 0, last_completed: 0 } }));
  await page.route("**/api/library**", (route) => route.fulfill({ json: { groups: [], items: [], cards: [], total: 0, page: 1, per_page: 24, facets: {}, scanning: false, indexing: false } }));
  await page.route("**/api/offline**", (route) => route.fulfill({ json: { entries: [], bytes: 0 } }));
  await page.route("**/api/tts/**", (route) => route.fulfill({ json: {} }));
}

/** Every text run with its measured contrast against its painted background. */
const contrastAudit = () => {
  const parse = (value) => {
    const match = String(value).match(/rgba?\(([^)]+)\)/);
    if (!match) return null;
    const parts = match[1].split(",").map(Number);
    return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
  };
  const luminance = (color) => {
    const channel = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * channel(color.r) + 0.7152 * channel(color.g) + 0.0722 * channel(color.b);
  };
  const background = (element) => {
    let node = element;
    while (node && node !== document.documentElement) {
      const color = parse(getComputedStyle(node).backgroundColor);
      if (color && color.a > 0.25) return color;
      node = node.parentElement;
    }
    return parse(getComputedStyle(document.body).backgroundColor) || { r: 13, g: 16, b: 21, a: 1 };
  };
  const failures = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const text = (node.textContent || "").trim();
    if (text.length < 3) continue;
    const element = node.parentElement;
    if (!element) continue;
    const style = getComputedStyle(element);
    if (style.visibility === "hidden" || style.display === "none" || Number(style.opacity) < 0.4) continue;
    const rect = element.getBoundingClientRect();
    if (rect.width < 8 || rect.height < 6) continue;
    const foreground = parse(style.color);
    if (!foreground) continue;
    const size = Number.parseFloat(style.fontSize);
    const bold = Number.parseInt(style.fontWeight, 10) >= 600;
    const need = size >= 24 || (size >= 18.66 && bold) ? 3 : 4.5;
    const behind = background(element);
    const high = Math.max(luminance(foreground), luminance(behind));
    const low = Math.min(luminance(foreground), luminance(behind));
    const ratio = (high + 0.05) / (low + 0.05);
    if (ratio < need - 0.01) {
      failures.push({ text: text.slice(0, 30), ratio: Math.round(ratio * 100) / 100, size, color: style.color });
    }
    if (size < 11) failures.push({ text: text.slice(0, 30), ratio: "font-size", size, color: style.color });
  }
  return failures;
};

test("the phone can reach every page, including the ones without a bottom-bar slot", async () => {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: "block" });
  const page = await context.newPage();
  await mockApi(page);
  try {
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
    await page.getByTestId("mobile-more").click();
    const sheet = page.getByTestId("more-sheet");
    await sheet.waitFor({ timeout: 5000 });
    for (const label of ["Tất cả job", "Minh hoạ", "Thống kê đọc", "API Keys", "Cài đặt dịch", "YAML nâng cao", "Giao diện"]) {
      assert.equal(await sheet.getByText(label, { exact: true }).count(), 1, `${label} must be in the Khác sheet`);
    }
    await sheet.getByText("Minh hoạ", { exact: true }).click();
    await page.waitForURL("**/illustrations", { timeout: 8000 });
  } finally {
    await browser.close();
  }
});

test("/jobs lists jobs and keeps its filter in the URL", async () => {
  const browser = await chromium.launch({ headless: true });
  // The service worker caches /api/jobs, and a cached response is served without
  // reaching page.route, so a reload would show real data instead of the mock.
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  const page = await context.newPage();
  await mockApi(page);
  try {
    await page.goto(`${baseUrl}jobs`, { waitUntil: "domcontentloaded" });
    await page.getByTestId("job-row").first().waitFor({ timeout: 8000 });
    assert.equal(await page.getByTestId("job-row").count(), 2);
    await page.getByRole("button", { name: /Gián đoạn/ }).click();
    await page.waitForURL("**status=interrupted**", { timeout: 5000 });
    await page.waitForFunction(() => document.querySelectorAll('[data-testid="job-row"]').length === 1, null, { timeout: 5000 });
    assert.equal(await page.getByTestId("job-row").count(), 1);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByTestId("job-row").first().waitFor({ timeout: 8000 });
    assert.equal(await page.getByTestId("job-row").count(), 1, "the filter survives a reload");
  } finally {
    await browser.close();
  }
});

for (const theme of ["dark", "light", "sepia"]) {
  test(`text stays readable in the ${theme} theme`, async () => {
    const browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
    await context.addInitScript((value) => localStorage.setItem("theme", value), theme);
    const page = await context.newPage();
    await mockApi(page);
    try {
      for (const path of ["/jobs", "/library"]) {
        await page.goto(baseUrl + path.replace(/^\//, ""), { waitUntil: "domcontentloaded" });
        await page.waitForTimeout(600);
        const failures = await page.evaluate(contrastAudit);
        assert.deepEqual(
          failures.slice(0, 5),
          [],
          `${path} in ${theme} has unreadable text: ${JSON.stringify(failures.slice(0, 5))}`,
        );
      }
    } finally {
      await browser.close();
    }
  });
}