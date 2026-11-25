// The phone tab bar, measured instead of eyeballed: every destination has to be
// a thumb-sized target, the labels have to fit without truncation, the columns
// have to match the number of destinations, and the bar has to lift itself
// above Android's navigation bar (which the WebView reports as `--safe-bottom`
// because `env(safe-area-inset-bottom)` is always 0 there).
import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:4173/";

const OWNER = { name: "chủ", role: "owner", authenticated: false, is_owner: true };

async function openShell(page, role = OWNER) {
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/api/auth/me")) return route.fulfill({ json: role });
    if (path.endsWith("/api/jobs")) return route.fulfill({ json: { jobs: [] } });
    return route.fulfill({ json: {} });
  });
  await page.goto(baseUrl);
  await page.getByTestId("mobile-nav").waitFor({ timeout: 20000 });
}

test("each destination is a thumb target, not a 34px sliver", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await openShell(page);

  const boxes = await page.getByTestId("mobile-nav").locator("a, button").evaluateAll((nodes) =>
    nodes.map((node) => {
      const box = node.getBoundingClientRect();
      return {
        label: (node.textContent || "").trim(),
        height: Math.round(box.height),
        width: Math.round(box.width),
        // A truncated label is the failure the screenshot shows: the text is
        // clipped inside its own box rather than wrapped.
        clipped: node.scrollWidth > node.clientWidth + 1,
      };
    }),
  );

  assert.equal(boxes.length, 5, "four shortcuts plus the More button");
  for (const box of boxes) {
    assert.ok(box.height >= 44, `${box.label} is only ${box.height}px tall`);
    assert.ok(box.width >= 56, `${box.label} is only ${box.width}px wide`);
    assert.equal(box.clipped, false, `${box.label} is truncated`);
  }
});

test("every destination looks like the same kind of thing", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 360, height: 740 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await openShell(page);

  const rows = await page.getByTestId("mobile-nav").locator("a, button").evaluateAll((nodes) =>
    nodes.map((node) => {
      const box = node.getBoundingClientRect();
      const icon = node.querySelector("svg")?.getBoundingClientRect();
      const label = node.querySelector("span")?.getBoundingClientRect();
      const style = getComputedStyle(node.querySelector("span"));
      return {
        label: (node.textContent || "").trim(),
        width: Math.round(box.width),
        height: Math.round(box.height),
        iconSize: icon ? `${Math.round(icon.width)}x${Math.round(icon.height)}` : "none",
        iconTop: icon ? Math.round(icon.top - box.top) : -1,
        textTop: label ? Math.round(label.top - box.top) : -1,
        fontSize: style.fontSize,
        fontWeight: Number(style.fontWeight),
      };
    }),
  );

  // The More button used to render at 16px next to 11px links: an unlayered
  // `button { font: inherit }` was beating every `text-*` utility, so its size
  // class did nothing. Balance is measurable, so measure it.
  const widths = new Set(rows.map((row) => row.width));
  const heights = new Set(rows.map((row) => row.height));
  const sizes = new Set(rows.map((row) => row.fontSize));
  const icons = new Set(rows.map((row) => row.iconSize));
  const iconTops = new Set(rows.map((row) => row.iconTop));
  const textTops = new Set(rows.map((row) => row.textTop));
  assert.equal(widths.size, 1, `columns differ: ${[...widths].join(", ")}`);
  assert.equal(heights.size, 1, `heights differ: ${[...heights].join(", ")}`);
  assert.equal(sizes.size, 1, `font sizes differ: ${[...sizes].join(", ")}`);
  assert.equal(icons.size, 1, `icon boxes differ: ${[...icons].join(", ")}`);
  assert.equal(iconTops.size, 1, `icons sit at different heights: ${[...iconTops].join(", ")}`);
  assert.equal(textTops.size, 1, `labels sit at different heights: ${[...textTops].join(", ")}`);
  // Emphasis is the only allowed difference.
  assert.deepEqual([...new Set(rows.slice(1).map((row) => row.fontWeight))], [500]);
});

test("the bar clears the system navigation bar through --safe-bottom", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await openShell(page);

  const measure = () => page.evaluate(() => {
    const nav = document.querySelector('[data-testid="mobile-nav"]');
    const items = [...nav.querySelectorAll("a, button")].map((node) => node.getBoundingClientRect().bottom);
    return {
      bottom: Math.round(nav.getBoundingClientRect().bottom),
      itemBottom: Math.round(Math.max(...items)),
      padded: getComputedStyle(nav).paddingBottom,
    };
  });

  const before = await measure();
  assert.equal(before.bottom, 844, "in a browser the bar's background reaches the viewport edge");
  assert.ok(before.itemBottom <= 844, "with no inset the items sit on the edge");

  // What MainActivity writes when Android reports a 24px navigation bar: the
  // background still paints behind the system bar, the tappable rows move up.
  await page.evaluate(() => document.documentElement.style.setProperty("--safe-bottom", "24px"));
  const after = await measure();
  assert.equal(after.padded, "24px");
  assert.equal(after.bottom, 844, "the background still reaches the edge");
  assert.ok(after.itemBottom <= 824, `items end at ${after.itemBottom}px, inside the system bar`);
});

test("a reader's bar is spread evenly, with no empty slot", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 360, height: 740 }, serviceWorkers: "block" });
  t.after(() => context.close());
  const page = await context.newPage();
  await openShell(page, { name: "reader", role: "reader", authenticated: true, is_owner: false });

  const boxes = await page.getByTestId("mobile-nav").locator("a, button").evaluateAll((nodes) =>
    nodes.map((node) => {
      const box = node.getBoundingClientRect();
      return { label: (node.textContent || "").trim(), left: Math.round(box.left), width: Math.round(box.width) };
    }),
  );
  // The grid was hard-coded to five columns, so a reader saw three items and
  // two empty slots at the right edge.
  assert.equal(boxes.length, 4);
  const last = boxes.at(-1);
  assert.ok(last.left + last.width > 360 - 12, `bar ends at ${last.left + last.width}px, not the edge`);
  const gaps = boxes.slice(1).map((box, index) => box.left - (boxes[index].left + boxes[index].width));
  assert.ok(Math.max(...gaps.map(Math.abs)) <= 4, `uneven gaps: ${gaps.join(", ")}`);
});
