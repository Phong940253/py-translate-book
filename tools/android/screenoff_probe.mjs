// Does read-aloud keep going with the screen off?
//
// The app plays chapter audio through `PlaybackService` (a media-playback
// foreground service), because a WebView page is frozen once the display goes
// dark. This probe checks the only claim that matters, with numbers: press play
// in the real UI, turn the screen off with the power key, wait, wake up, and
// compare the native playhead. A frozen page still reports `playing: true`, so
// the *position delta* is the measurement, not the flag.
//
// Usage (a chapter open in the app, server reachable):
//   node tools/android/screenoff_probe.mjs                # 60 s asleep
//   node tools/android/screenoff_probe.mjs --seconds 120
//
// Expected: after N seconds asleep the playhead has moved by roughly N seconds
// (or the chapter ended, which is also a pass — the service kept playing).
import { execFileSync } from "node:child_process";

const ADB = process.env.ADB || "F:/android/sdk/platform-tools/adb.exe";
const args = process.argv.slice(2);
const option = (name, fallback) => {
  const index = args.indexOf(name);
  return index >= 0 && args[index + 1] ? Number(args[index + 1]) : fallback;
};
const SECONDS = option("--seconds", 60);

const adb = (...rest) => execFileSync(ADB, rest, { encoding: "utf8", maxBuffer: 8 << 20 });

async function page() {
  const socket = adb("shell", "cat", "/proc/net/unix").match(/webview_devtools_remote_\d+/);
  if (!socket) throw new Error("no debuggable WebView: is the app running?");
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
      return settle("JS: " + (message.result.exceptionDetails.exception?.description
        || message.result.exceptionDetails.text));
    }
    settle(message.result?.result?.value ?? "");
  });
  const js = (expression) => new Promise((resolve) => {
    const callId = (id += 1);
    pending.set(callId, resolve);
    ws.send(JSON.stringify({ id: callId, method: "Runtime.evaluate",
      params: { expression, returnByValue: true, awaitPromise: true } }));
  });
  return { js, close: () => ws.close() };
}

const state = async (ref) => {
  const raw = await ref.js("window.PytbAudio ? window.PytbAudio.state() : ''");
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
};

const ref = await page();
if (!(await state(ref))) {
  ref.close();
  console.error("this build has no PytbAudio bridge");
  process.exit(2);
}

// Press play through the UI so the page's own session is what gets tested.
const opened = await ref.js(`(() => {
  const panel = [...document.querySelectorAll("button")]
    .find((n) => /Đọc aloud/i.test(n.getAttribute("aria-label") || ""));
  if (!panel) return "no panel";
  panel.click();
  return "opened";
})()`);
await new Promise((resolve) => setTimeout(resolve, 900));
const pressed = await ref.js(`(() => {
  const play = [...document.querySelectorAll("button")]
    .find((n) => /^(Đọc chương|Tiếp tục)$/.test(n.textContent.trim()));
  if (!play) return "already playing";
  play.click();
  return "pressed";
})()`);
console.log("ui:", opened, "/", pressed);

let before = null;
for (let attempt = 0; attempt < 30; attempt += 1) {
  await new Promise((resolve) => setTimeout(resolve, 500));
  const now = await state(ref);
  if (now?.playing) {
    before = now;
    break;
  }
}
if (!before) {
  ref.close();
  console.error("nothing started: open a chapter whose audio is cached, then retry");
  process.exit(3);
}
console.log(`before: chapter ${before.chapter}, position ${before.position.toFixed(1)} s`);

adb("shell", "input", "keyevent", "26");
await new Promise((resolve) => setTimeout(resolve, 1500));
// An always-on display goes to Dozing instead of Asleep.
const asleep = /mWakefulness=(Asleep|Dozing)/.test(adb("shell", "dumpsys", "power"));
console.log(`screen: ${asleep ? "asleep" : "STILL ON (power key did nothing)"}`);
if (!asleep) {
  // Playing on with the screen lit proves nothing, so it must not end in "ok".
  ref.close();
  console.error("FAILED: the screen never went off, nothing was measured");
  process.exit(4);
}

await new Promise((resolve) => setTimeout(resolve, SECONDS * 1000));

adb("shell", "input", "keyevent", "26");
await new Promise((resolve) => setTimeout(resolve, 1000));
adb("shell", "input", "keyevent", "82");
await new Promise((resolve) => setTimeout(resolve, 2000));

const after = await state(ref);
ref.close();
if (!after) {
  console.error("FAILED: the page lost its PytbAudio bridge while asleep");
  process.exit(1);
}
console.log(`after ${SECONDS}s: chapter ${after.chapter}, position ${after.position.toFixed(1)} s,`
  + ` playing ${after.playing}, ended ${after.ended}`);
const advanced = after.ended
  || after.chapter > before.chapter
  || after.position > before.position + SECONDS * 0.6;
console.log(advanced
  ? "ok: playback continued with the screen off"
  : "FAILED: the playhead did not move while the screen was off");
process.exit(advanced ? 0 : 1);
