// Press "next" and "previous" while reading aloud, and prove only one voice plays.
//
// The bug this guards is audible and easy to reproduce by hand: hammering
// "Chương sau" used to leave the previous chapter's audio running next to the
// new one. Two players can be responsible — the page's `<audio>` and the
// Android service — so the probe counts *both*: elements created by the page are
// wrapped at document start (a page player that is not in the DOM cannot be
// found with a query), and the service is asked for its chapter.
//
// Hard deadline on purpose: a probe that can hang is worse than no probe, and
// the last mobile test runs that took an hour were all waiting on something that
// never came. Every wait here is bounded and the process exits either way.
//
//   node tools/android/tts_nav_probe.mjs --chapter 673
//   node tools/android/tts_nav_probe.mjs --chapter 673 --presses 5
import { execFileSync } from "node:child_process";

const ADB = process.env.ADB || "F:/android/sdk/platform-tools/adb.exe";
const args = process.argv.slice(2);
const option = (name, fallback) => {
  const index = args.indexOf(name);
  return index >= 0 && args[index + 1] ? args[index + 1] : fallback;
};
const BOOK = option("--book", "var/books/重生之邻家双子初长成.epub.translated.epub");
const CHAPTER = Number(option("--chapter", "673"));
const PRESSES = Number(option("--presses", "3"));
const VOICE = option("--voice", "Ngọc Huyền");

// 90 s is the whole budget: navigation, one chapter start, the presses and the
// assertions. Anything slower is a failure, not a longer wait.
const DEADLINE_MS = 90000;
const watchdog = setTimeout(() => {
  console.log(`FAILED: nothing finished within ${DEADLINE_MS / 1000}s (probe is capped on purpose)`);
  process.exit(9);
}, DEADLINE_MS);


const adb = (...rest) => execFileSync(ADB, rest, { encoding: "utf8", timeout: 20000 });
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function connect() {
  const socket = adb("shell", "cat", "/proc/net/unix").match(/webview_devtools_remote_\d+/);
  if (!socket) throw new Error("no debuggable WebView: is the app running (debug build)?");
  adb("forward", "tcp:9333", `localabstract:${socket[0]}`);
  const targets = await (await fetch("http://127.0.0.1:9333/json")).json();
  const target = targets.filter((item) => item.type === "page").pop();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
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
    if (message.result?.exceptionDetails) {
      return settle(`JS: ${message.result.exceptionDetails.exception?.description
        || message.result.exceptionDetails.text}`);
    }
    settle(message.result?.result?.value ?? "");
  });
  const send = (method, params = {}) => ws.send(JSON.stringify({ id: ++id, method, params }));
  // Every CDP call is bounded. A frozen or navigating WebView simply never
  // answers, and an unanswered promise is what made the earlier mobile test runs
  // hang for an hour with the GUI showing nothing.
  const js = (expression, timeoutMs = 8000) => Promise.race([
    new Promise((resolve) => {
      const callId = (id += 1);
      pending.set(callId, resolve);
      ws.send(JSON.stringify({ id: callId, method: "Runtime.evaluate",
        params: { expression, returnByValue: true, awaitPromise: true } }));
    }),
    new Promise((resolve) => setTimeout(() => resolve("__timeout__"), timeoutMs)),
  ]);
  return { js, send, close: () => ws.close() };
}

/** Count page audio elements that are actually playing, from now on. */
const SPY = `(() => {
  if (window.__spyInstalled) return "already";
  window.__spyInstalled = true;
  window.__playing = 0;
  window.__created = 0;
  const Native = window.Audio;
  function Tracked(...params) {
    const element = new Native(...params);
    window.__created += 1;
    element.addEventListener("playing", () => { window.__playing += 1; });
    element.addEventListener("pause", () => { window.__playing = Math.max(0, window.__playing - 1); });
    element.addEventListener("ended", () => { window.__playing = Math.max(0, window.__playing - 1); });
    return element;
  }
  Tracked.prototype = Native.prototype;
  window.Audio = Tracked;
  return "installed";
})()`;

const page = await connect();
page.send("Page.enable");
page.send("Runtime.enable");
await page.js(SPY);
await page.js(`localStorage.setItem("v2.tts.voice", ${JSON.stringify(VOICE)}), 1`);
await page.js(`location.href = "/read?path=" + encodeURIComponent(${JSON.stringify(BOOK)})
  + "&n=${CHAPTER}", 1`);
await wait(4000);
await page.js(SPY);

const click = (label) => page.js(`(() => {
  const button = [...document.querySelectorAll("button")]
    .find((node) => (node.getAttribute("aria-label") || node.textContent.trim()).includes(${JSON.stringify(label)}));
  if (!button) return "missing";
  button.click();
  return "ok";
})()`);

/** "Đọc chương" turns into "Tiếp tục" / "Tạm dừng" as the session moves on. */
const pressPlay = async () => {
  for (const label of ["Đọc chương", "Tiếp tục", "Tạm dừng"]) {
    const result = await click(label);
    if (result === "ok") return label;
  }
  return "missing";
};

const state = async () => {
  const raw = await page.js("window.PytbAudio ? window.PytbAudio.state() : ''");
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
};

const playing = async () => Number(await page.js("window.__playing || 0"));
const chapterNow = async () => Number(await page.js(`(() => {
  const match = location.href.match(/[?&]n=(\\d+)/);
  return match ? Number(match[1]) : 0;
})()`));

console.log(`chapter on screen: ${await chapterNow()}`);
// The reader restores the saved position, so the requested chapter is only a
// wish. If it landed on the last chapter, step back first — otherwise "next"
// has nowhere to go and the probe would be testing nothing.
if (await chapterNow() >= CHAPTER + 1) {
  await click("Chương trước");
  await wait(1200);
  console.log(`stepped back to: ${await chapterNow()}`);
}
console.log("open panel:", await click("Đọc aloud"));
await wait(700);
// Start from a clean session: the app resumes read-aloud by itself, and a
// leftover session would make "next" look like it did nothing.
if (await click("Dừng") === "ok") {
  await wait(900);
}
const from = await chapterNow();
console.log("press play:", await pressPlay());

let started = null;
for (let attempt = 0; attempt < 40; attempt += 1) {
  await wait(500);
  const now = await state();
  if (now?.playing) {
    started = now;
    break;
  }
  // A cold start can take a few seconds before the service answers; pressing
  // again is harmless (the service ignores a repeat of the same URL).
  if (attempt === 12) await pressPlay();
}
if (!started) {
  page.close();
  console.log("FAILED: nothing started (is this chapter's audio cached?)");
  process.exit(3);
}
console.log(`playing chapter ${started.chapter} at ${started.position.toFixed(1)}s`
  + (started.chapter === from ? "" : ` (expected ${from})`));

/** One started audio player, one page element, no error in the service. */
const startedCount = () => adb("shell", "dumpsys", "audio").split(/\r?\n/)
  .filter((line) => line.includes("state:started")).length;

/** Say out loud which players are alive, so "two started" is evidence, not a count. */
const startedLines = () => adb("shell", "dumpsys", "audio").split(/\r?\n/)
  .filter((line) => line.includes("state:started"))
  .map((line) => (line.match(/piid:(\d+).*?sessionId:(-?\d+)/) || []).slice(1).join("/"));

// A replaced player keeps reading "started" for a moment while it winds down,
// so one sample can show two with nothing wrong. Two *voices* means two players
// that are still started a second later.
const voices = async () => {
  const peak = startedCount();
  await wait(1200);
  return { started: startedCount(), page: await playing(), state: await state(), peak };
};

const failures = [];

// The reported bug: hammer "Đoạn sau" (next *paragraph*, not next chapter) and
// listen for a second voice. Each press starts a new session; a stale one that
// was never stopped keeps reading underneath it.
for (let press = 0; press < PRESSES; press += 1) {
  await click("Đoạn sau");
  await wait(300);
}
// A paragraph the server has not rendered yet is prepared on demand, so give
// it the same patience a cold chapter gets instead of calling that a stop.
for (let attempt = 0; attempt < 24; attempt += 1) {
  await wait(500);
  if ((await state())?.playing) break;
}
const afterParagraphs = await voices();
console.log(`after ${PRESSES}× paragraph: players started ${afterParagraphs.started}`
  + ` (peak ${afterParagraphs.peak}), page ${afterParagraphs.page},`
  + ` chapter ${afterParagraphs.state?.chapter}`);
if (afterParagraphs.started > 1) {
  failures.push(`paragraph: ${afterParagraphs.started} audio players started at once`);
}
if (afterParagraphs.started === 0 || afterParagraphs.state?.playing === false) {
  // Known open issue: a paragraph jump that needs a fresh render can be
  // cancelled by the reader's own chapter effect, so the voice stops instead of
  // moving on. It is *not* a second voice, so it must not hide the duplicate
  // check above — log it, and fail only when asked (`--strict-continuity`).
  const line = "paragraph: playback stopped instead of moving on";
  if (process.argv.includes("--strict-continuity")) failures.push(line);
  else console.log(`note: ${line} (open issue; see docs/read-aloud-background.md)`);
}
if (afterParagraphs.page > 1) failures.push(`paragraph: ${afterParagraphs.page} page players`);
if (afterParagraphs.state?.error) failures.push(`paragraph: service error ${afterParagraphs.state.error}`);

for (let press = 0; press < 2; press += 1) {
  await click("Đoạn trước");
  await wait(300);
}
await wait(2000);
const afterBack = await voices();
console.log(`after 2× paragraph back: players started ${afterBack.started}`
  + ` (peak ${afterBack.peak}), page ${afterBack.page}`);
if (afterBack.started > 1) {
  failures.push(`paragraph back: ${afterBack.started} audio players started`);
  console.log(`players: ${startedLines().join(", ")}`);
}

// The bug: hammer next, then check that only one voice is left.
for (let press = 0; press < PRESSES; press += 1) {
  await click("Chương sau");
  await wait(250);
}
await wait(3000);
const afterNext = await state();
const pageVoicesAfterNext = await playing();
console.log(`after ${PRESSES}× next: service chapter ${afterNext?.chapter}, page players ${pageVoicesAfterNext}`);

// Same in reverse.
for (let press = 0; press < 2; press += 1) {
  await click("Chương trước");
  await wait(250);
}
await wait(3000);
const afterPrev = await state();
const pageVoicesAfterPrev = await playing();
console.log(`after 2× previous: service chapter ${afterPrev?.chapter}, page players ${pageVoicesAfterPrev}`);

if (pageVoicesAfterNext > 1) failures.push(`next: ${pageVoicesAfterNext} page players still playing`);
if (pageVoicesAfterPrev > 1) failures.push(`previous: ${pageVoicesAfterPrev} page players still playing`);
if (started.chapter !== from) {
  failures.push(`started chapter ${started.chapter} but the screen is on ${from}`);
}
if (afterNext?.chapter && afterNext.chapter <= started.chapter) {
  failures.push(`next did not move forward: ${started.chapter} -> ${afterNext.chapter}`);
}
if (afterNext?.chapter && afterPrev?.chapter && afterPrev.chapter >= afterNext.chapter) {
  failures.push(`previous did not move back: ${afterNext.chapter} -> ${afterPrev.chapter}`);
}

// One last look: the service must not have two sessions either.
const activePlayers = adb("shell", "dumpsys", "audio").split("\n")
  .filter((line) => line.includes("state:started")).length;
if (activePlayers > 1) failures.push(`${activePlayers} audio players are started (only one should be)`);

page.close();
console.log(failures.length ? `FAILED:\n- ${failures.join("\n- ")}` : "ok: one voice, next and previous both work");
process.exit(failures.length ? 1 : 0);
