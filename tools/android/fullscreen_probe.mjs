// Fullscreen on the app shell: does the status bar's *space* come back, or only
// its icons?
//
// Hiding the system bars is the easy half and looks right in a screenshot. The
// bug this probe exists for is the other half: the window keeps reserving the
// status bar's height (`fitsSystemWindows`), so the icons vanish and an empty
// band stays. A screenshot cannot tell the two apart — the band is the page's
// own background either way — so this reads the three numbers that can:
//
//   * `--safe-top` / `--safe-bottom` (what the page was told to avoid),
//   * `window.innerHeight` (the space the page actually got),
//   * `window.__pytbFullscreen` = "on,fits,webviewPx,displayPx" (published by
//     `MainActivity.publishFullscreenFacts`; `fits=1` means the band is back).
//
// Usage (emulator or phone already showing a chapter, app debuggable):
//   node tools/android/fullscreen_probe.mjs            # measures, toggles, measures
//   node tools/android/fullscreen_probe.mjs --no-toggle
import { execFileSync } from "node:child_process";

const ADB = process.env.ADB || "F:/android/sdk/platform-tools/adb.exe";
const adb = (...args) => execFileSync(ADB, args, { encoding: "utf8" });

function firstMatch(text, pattern) {
  const match = text.match(pattern);
  return match ? match[0] : null;
}

async function pageTarget() {
  const socket = firstMatch(adb("shell", "cat", "/proc/net/unix"), /webview_devtools_remote_\d+/);
  if (!socket) throw new Error("no debuggable WebView: is the app running and debuggable?");
  adb("forward", "tcp:9333", `localabstract:${socket}`);
  const targets = await (await fetch("http://127.0.0.1:9333/json")).json();
  const page = targets.filter((target) => target.type === "page").pop();
  if (!page) throw new Error("WebView has no page target");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  let id = 0;
  const pending = new Map();
  ws.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    const settle = pending.get(message.id);
    if (!settle) return;
    pending.delete(message.id);
    settle(message.result?.result?.value ?? message.result?.exceptionDetails?.exception?.description ?? "");
  });
  const js = (expression) => new Promise((resolve) => {
    const callId = (id += 1);
    pending.set(callId, resolve);
    ws.send(JSON.stringify({
      id: callId,
      method: "Runtime.evaluate",
      params: { expression, returnByValue: true, awaitPromise: true },
    }));
  });
  return { js, close: () => ws.close() };
}

const SAMPLE = `(() => {
  const root = document.documentElement;
  const style = getComputedStyle(root);
  const facts = (window.__pytbFullscreen || "").split(",").map(Number);
  return JSON.stringify({
    safeTop: style.getPropertyValue("--safe-top").trim(),
    safeBottom: style.getPropertyValue("--safe-bottom").trim(),
    innerHeight: window.innerHeight,
    // "on,fits,webviewPx,displayPx" — absent on a build without the hook.
    fullscreen: facts[0] === 1,
    fitsSystemWindows: facts[1] === 1,
    webviewPx: facts[2] || 0,
    displayPx: facts[3] || 0,
    bandPx: facts[3] && facts[2] ? facts[3] - facts[2] : 0,
    dpr: devicePixelRatio,
  });
})()`;

const px = (value) => Number.parseInt(String(value).replace("px", ""), 10) || 0;

function check(label, sample, { expectFullscreen }) {
  const failures = [];
  if (sample.fullscreen !== expectFullscreen) {
    failures.push(`${label}: __pytbFullscreen says fullscreen=${sample.fullscreen}`);
  }
  if (expectFullscreen) {
    if (px(sample.safeTop) !== 0) failures.push(`${label}: --safe-top is ${sample.safeTop} (expected 0)`);
    if (px(sample.safeBottom) !== 0) failures.push(`${label}: --safe-bottom is ${sample.safeBottom} (expected 0)`);
    if (sample.fitsSystemWindows) failures.push(`${label}: the window still fits system windows (band stays)`);
    if (sample.bandPx > 1) failures.push(`${label}: WebView is ${sample.bandPx}px shorter than the display`);
  }
  return failures;
}

const result = await pageTarget();
const toggle = !process.argv.includes("--no-toggle");
const before = JSON.parse(await result.js(SAMPLE));
console.log("before ", JSON.stringify(before));

if (!toggle) {
  const failures = check("before", before, { expectFullscreen: before.fullscreen });
  result.close();
  console.log(failures.length ? failures.join("\n") : "ok (measured only)");
  process.exit(failures.length ? 1 : 0);
}

const clicked = await result.js(`(() => {
  const button = [...document.querySelectorAll("button")]
    .find((node) => /toàn màn hình/i.test(node.getAttribute("aria-label") || ""));
  if (!button) return "missing";
  button.click();
  return "ok";
})()`);
if (clicked !== "ok") {
  result.close();
  console.error("no fullscreen button on this page: open a chapter first");
  process.exit(2);
}
await new Promise((resolve) => setTimeout(resolve, 1200));
const after = JSON.parse(await result.js(SAMPLE));
console.log("after  ", JSON.stringify(after));

// Leave the app as we found it.
await result.js(`(() => {
  const button = [...document.querySelectorAll("button")]
    .find((node) => /toàn màn hình/i.test(node.getAttribute("aria-label") || ""));
  if (button) button.click();
})()`);
result.close();

const failures = [
  ...check("after", after, { expectFullscreen: true }),
  ...(after.fullscreen && px(after.safeTop) === px(before.safeTop) && px(before.safeTop) > 0
    ? ["after: the top inset did not collapse, the reserved band is still measured"]
    : []),
];
console.log(failures.length ? failures.join("\n") : "ok: bars hidden and the space was reclaimed");
process.exit(failures.length ? 1 : 0);
