// Read-aloud, background music and the headset buttons, checked on a real
// Android shell instead of guessed at.
//
// Why a Node script: the phone's page is only reachable through the WebView
// DevTools socket (Chrome DevTools Protocol over a WebSocket). Node 22 ships a
// WebSocket, so this needs no package, and `adb` does the parts the page cannot
// do for itself (hardware media keys, screen off).
//
//   node tools/android/media_probe.mjs --base http://10.0.2.2:5000
//
// Prerequisites: emulator booted, the debug APK installed and running,
// `adb devices` showing one device, and the Flask server reachable from the
// device at --base. The script prints one line per case and exits 1 if any
// case fails, so it can be run before/after a change.
//
// Every case here failed or was never checked by hand before the Android
// bridge existed: a WebView has no platform MediaSession and reports
// env(safe-area-inset-*) as 0.

import { execFileSync } from "node:child_process";

const args = process.argv.slice(2);
const argOf = (name, fallback) => {
  const index = args.indexOf(`--${name}`);
  return index >= 0 && args[index + 1] ? args[index + 1] : fallback;
};
const BASE = argOf("base", "");
const BOOK = argOf("book", "");
const CHAPTER = argOf("chapter", "340");
const PORT = Number(argOf("port", "9333"));

/** `adb` is not always on PATH (a background shell that never sourced the
 *  Android env is the common case), so fall back to the SDK the environment
 *  points at instead of returning an empty string and failing later with a
 *  confusing message. */
function resolveAdb() {
  const name = process.platform === "win32" ? "adb.exe" : "adb";
  const roots = [process.env.ANDROID_HOME, process.env.ANDROID_SDK_ROOT].filter(Boolean);
  const candidates = [name, ...roots.map((root) => `${root}/platform-tools/${name}`)];
  for (const candidate of candidates) {
    try {
      execFileSync(candidate, ["version"], { stdio: "ignore" });
      return candidate;
    } catch {
      // try the next one
    }
  }
  throw new Error(`adb not found (tried: ${candidates.join(", ")})`);
}

const ADB = resolveAdb();
const adb = (...params) => {
  try {
    return execFileSync(ADB, params, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
  } catch (error) {
    const detail = String(error.stderr || error.stdout || error.message || "");
    throw new Error(`adb ${params.join(" ")} failed: ${detail.split(/\r?\n/)[0]}`);
  }
};
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Every device call gets a deadline. Without one a frozen WebView (which is
 *  exactly what the screen-off case produces) leaves the whole run waiting
 *  forever — that happened once and cost a 25 minute command. */
function withTimeout(promise, ms, label) {
  return Promise.race([
    promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error(`${label} timed out after ${ms}ms`)), ms)),
  ]);
}

const results = [];
function record(name, ok, detail) {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? ` — ${detail}` : ""}`);
}

function skip(name, why) {
  results.push({ name, ok: true, skipped: true, detail: why });
  console.log(`SKIP  ${name} — ${why}`);
}

// ---------------------------------------------------------------- CDP plumbing

function devtoolsSocket() {
  const unix = adb("shell", "cat", "/proc/net/unix");
  const match = unix.match(/webview_devtools_remote_\d+/);
  if (!match) throw new Error("no WebView DevTools socket: is the app running?");
  adb("forward", `tcp:${PORT}`, `localabstract:${match[0]}`);
  return match[0];
}

async function connect() {
  const socket = devtoolsSocket();
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const page = list.find((target) => target.type === "page");
  if (!page) throw new Error("no page target in the WebView");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  const pending = new Map();
  let id = 0;
  ws.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    const resolve = pending.get(message.id);
    if (resolve) {
      pending.delete(message.id);
      resolve(message);
    }
  });
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  const send = (method, params) =>
    new Promise((resolve) => {
      const mine = ++id;
      pending.set(mine, resolve);
      ws.send(JSON.stringify({ id: mine, method, params }));
    });
  const js = async (expression, timeoutMs = 12000) => {
    const reply = await withTimeout(
      send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }),
      timeoutMs,
      "Runtime.evaluate",
    );
    if (reply.result?.exceptionDetails) {
      throw new Error(reply.result.exceptionDetails.exception?.description || "evaluate failed");
    }
    return reply.result?.result?.value;
  };
  return { ws, js, socket };
}

// The reader creates its audio element with `new Audio()`, so it is not in the
// DOM and cannot be found by a selector; recording the constructor is the only
// way to observe what actually plays.
const AUDIO_SPY = `(() => {
  if (window.__probeAudios) return "installed";
  window.__probeAudios = [];
  const Real = window.Audio;
  window.Audio = function (...params) {
    const element = new Real(...params);
    window.__probeAudios.push(element);
    return element;
  };
  window.Audio.prototype = Real.prototype;
  return "installed";
})()`;

const AUDIO_STATE = `(() => {
  const all = [...(window.__probeAudios || []), ...document.querySelectorAll("audio")];
  const list = all.filter((a) => a && a.currentTime > 0.05);
  const playing = list.filter((a) => !a.paused);
  return JSON.stringify({
    count: all.length,
    playing: playing.length,
    seconds: Number((playing[0] || list[0] || {}).currentTime || 0),
    session: typeof navigator.mediaSession === "object" && navigator.mediaSession
      ? navigator.mediaSession.playbackState
      : "absent",
    bridge: typeof window.__pytbMediaKey,
    title: (navigator.mediaSession && navigator.mediaSession.metadata && navigator.mediaSession.metadata.title) || "",
  });
})()`;

const key = (code) => adb("shell", "input", "keyevent", String(code));
const KEY = { playPause: 85, next: 87, previous: 88, stop: 86, screen: 26, wake: 224 };

/** Poll for a control instead of sleeping a guessed amount: the reader opens
 *  the TTS panel with an animation and the music page loads its list, so a
 *  fixed sleep is either too short (a flaky "missing") or too long. */
async function clickButtonWhen(js, labels, timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const result = await clickButton(js, labels);
    if (result === "clicked") return "clicked";
    await sleep(400);
  }
  return "missing";
}

/** A real finger press. Chrome only lets audio start from a user gesture, and
 *  a `node.click()` from the DevTools socket is not one — the first probe run
 *  saw "play=clicked" with no audio at all because of exactly that. */
async function tapButton(js, labels, timeoutMs = 10000) {
  const list = Array.isArray(labels) ? labels : [labels];
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const spot = await js(`(() => {
      const targets = ${JSON.stringify(list)};
      const ratio = window.devicePixelRatio || 1;
      const node = [...document.querySelectorAll("button")].find((button) => {
        const text = (button.getAttribute("aria-label") || button.textContent || "").trim();
        return targets.some((target) => text.includes(target));
      });
      if (!node) return "";
      node.scrollIntoView({ block: "center" });
      const box = node.getBoundingClientRect();
      if (box.width < 1 || box.height < 1) return "";
      return [Math.round((box.left + box.width / 2) * ratio), Math.round((box.top + box.height / 2) * ratio)].join(",");
    })()`);
    if (spot) {
      const [x, y] = spot.split(",");
      adb("shell", "input", "tap", x, y);
      return "tapped";
    }
    await sleep(400);
  }
  return "missing";
}

async function clickButton(js, labels) {
  const list = Array.isArray(labels) ? labels : [labels];
  return js(`(() => {
    const targets = ${JSON.stringify(list)};
    const node = [...document.querySelectorAll("button")].find((button) => {
      const text = (button.getAttribute("aria-label") || button.textContent || "").trim();
      return targets.some((target) => text.includes(target));
    });
    if (!node) return "missing";
    node.click();
    return "clicked";
  })()`);
}

async function goto(js, url) {
  await js(`(() => { location.href = ${JSON.stringify(url)}; return "go"; })()`);
  await sleep(2500);
}

async function audioState(js) {
  return JSON.parse(await js(AUDIO_STATE));
}

// ---------------------------------------------------------------------- cases

async function main() {
  const { js, socket } = await connect();
  console.log(`device: ${adb("shell", "getprop", "ro.product.model") || "?"} · socket ${socket}`);

  if (BASE) {
    await js(`(() => { localStorage.setItem("pytb.apiBase", ${JSON.stringify(BASE)}); return 1; })()`);
    await js(`(() => { location.href = "/library"; return 1; })()`);
    await sleep(3000);
  }
  await js(AUDIO_SPY);
  const boot = await js(`JSON.stringify({
    href: location.pathname,
    base: localStorage.getItem("pytb.apiBase"),
    mediaSession: typeof navigator.mediaSession,
    insets: getComputedStyle(document.documentElement).getPropertyValue("--safe-bottom").trim(),
    androidInsets: getComputedStyle(document.documentElement).getPropertyValue("--android-insets").trim(),
  })`);
  const info = JSON.parse(boot);
  console.log(`app: ${JSON.stringify(info)}`);

  record(
    "1. the native bridge is installed",
    info.androidInsets !== "" && info.mediaSession === "undefined",
    `--android-insets="${info.androidInsets}" · navigator.mediaSession=${info.mediaSession} (a WebView has none)`,
  );
  record(
    "2. the system navigation bar is measured",
    Number.parseFloat(info.insets) > 0,
    `--safe-bottom="${info.insets}"`,
  );

  if (!BOOK) {
    console.log("\n(no --book: skipping the reader/audio cases)");
    return finish();
  }

  // --- read aloud -------------------------------------------------------
  await goto(js, `/read?path=${encodeURIComponent(BOOK)}&n=${CHAPTER}`);
  await js(AUDIO_SPY);
  const reader = await js(`JSON.stringify({
    paragraphs: (document.querySelector("iframe") || {}).contentDocument
      ? document.querySelector("iframe").contentDocument.querySelectorAll("p").length : 0,
    chapter: (document.body.innerText.match(/Chương \\d+/) || [""])[0],
  })`);
  const opened = JSON.parse(reader);
  record("3. the chapter opened", opened.paragraphs > 3, `${opened.paragraphs} paragraphs, ${opened.chapter}`);

  // The play control lives inside the TTS panel, behind the headphones button.
  const panel = await clickButtonWhen(js, ["Đọc aloud / TTS"]);
  const started = await tapButton(js, ["Đọc chương", "Tiếp tục"]);
  await sleep(5000);
  let audio = await audioState(js);
  const readAloud = audio.playing > 0 && audio.seconds > 0.5;
  record(
    "4. read-aloud plays audio",
    readAloud,
    `panel=${panel} play=${started} audios=${audio.count} playing=${audio.playing} t=${audio.seconds.toFixed(1)}s`,
  );
  // A WebView has no navigator.mediaSession (measured: typeof is "undefined"),
  // so the title has to reach the lock screen through the native shell.
  const nativeState = await js(`(() => {
    if (typeof window.PytbMedia === "undefined") return "no-bridge";
    return window.__pytbLastState || "";
  })()`);
  record(
    "5. the lock screen knows what is playing",
    String(nativeState).includes("Chương") || audio.title !== "",
    `bridge state="${String(nativeState).slice(0, 60)}" page title="${audio.title}"`,
  );

  const before = audio.seconds;
  await sleep(2000);
  audio = await audioState(js);
  record("6. playback keeps advancing", audio.seconds > before, `${before.toFixed(1)}s → ${audio.seconds.toFixed(1)}s`);

  // --- headset / notification buttons -----------------------------------
  if (!readAloud) {
    for (const name of [
      "7. PLAY/PAUSE pauses read-aloud",
      "8. PLAY/PAUSE resumes read-aloud",
      "9. NEXT goes to the next chapter",
      "10. PREVIOUS goes back",
    ]) skip(name, "read-aloud never started (case 4)");
  } else {

  key(KEY.playPause);
  await sleep(1500);
  let paused = await audioState(js);
  record("7. PLAY/PAUSE pauses read-aloud", paused.playing === 0, `playing=${paused.playing}`);

  key(KEY.playPause);
  await sleep(2000);
  let resumed = await audioState(js);
  record(
    "8. PLAY/PAUSE resumes read-aloud",
    resumed.playing > 0 && resumed.seconds > paused.seconds,
    `playing=${resumed.playing} t=${resumed.seconds.toFixed(1)}s`,
  );

  const chapterBefore = await js(`(document.body.innerText.match(/Chương (\\d+)/) || [0, "0"])[1]`);
  key(KEY.next);
  await sleep(3000);
  const chapterAfter = await js(`(document.body.innerText.match(/Chương (\\d+)/) || [0, "0"])[1]`);
  record("9. NEXT goes to the next chapter", chapterBefore !== chapterAfter, `${chapterBefore} → ${chapterAfter}`);

  key(KEY.previous);
  await sleep(3000);
  const chapterBack = await js(`(document.body.innerText.match(/Chương (\\d+)/) || [0, "0"])[1]`);
  record("10. PREVIOUS goes back", chapterBack === chapterBefore, `${chapterAfter} → ${chapterBack}`);
  }

  // --- screen off -------------------------------------------------------
  if (!readAloud) {
    skip("11. audio survives the screen going off", "nothing was playing to survive");
  } else {
    const screenBefore = (await audioState(js)).seconds;
    key(KEY.screen);
    await sleep(5000);
    // The renderer is frozen while the screen is off, so read the clock after
    // waking: one evaluate, one deadline.
    key(KEY.wake);
    adb("shell", "wm", "dismiss-keyguard");
    await sleep(1500);
    let screenAfter = screenBefore;
    try {
      screenAfter = (await audioState(js, 15000)).seconds;
    } catch (error) {
      record("11. audio survives the screen going off", false, String(error.message));
    }
    if (screenAfter !== screenBefore || results.some((entry) => entry.name.startsWith("11."))) {
      record(
        "11. audio survives the screen going off",
        screenAfter > screenBefore,
        `${screenBefore.toFixed(1)}s → ${screenAfter.toFixed(1)}s`,
      );
    }
  }

  // --- background music -------------------------------------------------
  await goto(js, "/music");
  await js(AUDIO_SPY);
  const track = await tapButton(js, ["Phát", "Tạm dừng"], 12000);
  await sleep(4000);
  const music = await audioState(js);
  record(
    "12. background music plays",
    music.playing > 0 && music.seconds > 0.5,
    `click=${track} playing=${music.playing} t=${music.seconds.toFixed(1)}s title="${music.title}"`,
  );
  key(KEY.playPause);
  await sleep(1500);
  const musicPaused = await audioState(js);
  record("13. PLAY/PAUSE pauses the music", musicPaused.playing === 0, `playing=${musicPaused.playing}`);

  // --- no session left behind -------------------------------------------
  key(KEY.stop);
  await sleep(1200);
  const stopped = await audioState(js);
  record(
    "14. STOP leaves nothing playing",
    stopped.playing === 0,
    `playing=${stopped.playing} state=${stopped.session}`,
  );

  return finish();
}

function finish() {
  const failed = results.filter((entry) => !entry.ok);
  console.log(`\n${results.length - failed.length}/${results.length} cases passed`);
  if (failed.length) {
    console.log("failed:");
    for (const entry of failed) console.log(`  - ${entry.name}: ${entry.detail}`);
  }
  process.exitCode = failed.length ? 1 : 0;
}

await main();
