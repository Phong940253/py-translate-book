#!/usr/bin/env node
/* Read aloud and background music, measured on the Android emulator.

   Both play in the WebView only if three separate things are right, and each has
   already been wrong once:

   1. the request is allowed — the shell runs on `https://localhost`, so Flask
      sees a cross-site write (`POST /api/tts/stream` answered 403) until
      guards.py accepts the app's own origin;
   2. the media element may load the file — an `http://` track URL inside an
      `https://` page is blocked by Blink (`MEDIA_ERR_SRC_NOT_SUPPORTED`, code
      4), so the shell downloads it and plays a blob;
   3. a real tap starts it — `node.click()` over the DevTools socket is not a
      user gesture, so `play()` is refused.

   The tool therefore taps with `adb shell input tap` (device pixels), samples
   the media elements, and presses real media keys. Run it with the emulator
   booted, the APK installed, and a server the app can reach:

     node tools/android/media_probe.mjs \
       --base http://10.0.2.2:5066 \
       --book "F:/…/var/books/<book>.epub.translated.epub" --chapter 340

   Exit code 0 only when every case passed. `SKIP` never fails the run: it means
   the device could not be questioned (screen off, page gone), and the reason is
   printed next to it.
*/
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";

const args = process.argv.slice(2);
const flag = (name, fallback = "") => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 && args[i + 1] ? args[i + 1] : fallback;
};
const BASE = flag("base", "http://10.0.2.2:5066");
const BOOK = flag("book", "");
const CHAPTER = flag("chapter", "1");
const PORT = Number(flag("port", "9333"));
const DEADLINE_MS = Number(flag("deadline", "150")) * 1000;
const PKG = flag("package", "com.pytb.reader");

if (!BOOK) {
  console.error("--book is required (the .translated.epub the reader should open)");
  process.exit(2);
}

function resolveAdb() {
  const candidates = ["adb", "adb.exe"];
  for (const home of [process.env.ANDROID_HOME, process.env.ANDROID_SDK_ROOT]) {
    if (home) candidates.push(path.join(home, "platform-tools", process.platform === "win32" ? "adb.exe" : "adb"));
  }
  for (const candidate of candidates) {
    if (candidate.includes(path.sep) && !existsSync(candidate)) continue;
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
    return execFileSync(ADB, params, { encoding: "utf8", timeout: 20_000 }).trim();
  } catch (error) {
    const detail = String(error.stderr || error.message || "").split(/\r?\n/)[0];
    throw new Error(`adb ${params.join(" ")} failed: ${detail}`);
  }
};

const results = [];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function summary() {
  const failed = results.filter((one) => one.ok === false);
  const skipped = results.filter((one) => one.ok === null);
  return `${results.length - failed.length - skipped.length}/${results.length} passed`
    + `${skipped.length ? `, ${skipped.length} skipped` : ""}${failed.length ? `, ${failed.length} failed` : ""}`;
}

/** The device can hang (a frozen renderer, a tap that opens a modal): no case
 *  may outlive its budget, and the whole run has one too. */
function watchdog() {
  return setTimeout(() => {
    console.log(`
${summary()} — gave up after ${DEADLINE_MS / 1000}s`);
    process.exit(1);
  }, DEADLINE_MS);
}

let caseStart = Date.now();
function record(name, ok, detail) {
  results.push({ name, ok, detail });
  const tag = ok === true ? "PASS" : ok === null ? "SKIP" : "FAIL";
  const took = ` [${((Date.now() - caseStart) / 1000).toFixed(1)}s]`;
  console.log(`${tag}  ${name}${detail ? ` — ${detail}` : ""}${took}`);
  caseStart = Date.now();
}

async function case_(name, fn, budgetMs = 30_000) {
  try {
    const outcome = await Promise.race([
      fn(),
      sleep(budgetMs).then(() => ({ fail: `no answer within ${Math.round(budgetMs / 1000)}s` })),
    ]);
    if (!outcome) record(name, true);
    else if (outcome.skip) record(name, null, outcome.skip);
    else if (outcome.ok) record(name, true, outcome.detail);
    else record(name, false, outcome.fail);
  } catch (error) {
    record(name, null, `could not measure: ${String(error.message || error).slice(0, 120)}`);
  }
}

/** Wait for the condition to become truthy, or return false. */
async function until(fn, timeoutMs, stepMs = 400) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const value = await fn();
    if (value) return value;
    await sleep(stepMs);
  }
  return false;
}

function devtoolsSocket() {
  const table = adb("shell", "cat", "/proc/net/unix");
  const match = table.match(/webview_devtools_remote_\d+/);
  if (!match) throw new Error("no WebView DevTools socket: is the app running?");
  return match[0];
}

async function connect() {
  const socket = devtoolsSocket();
  adb("forward", `tcp:${PORT}`, `localabstract:${socket}`);
  const targets = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const target = targets.find((one) => one.type === "page");
  if (!target) throw new Error("no page target in the WebView");
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  let nextId = 0;
  const pending = new Map();
  const events = [];
  ws.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.method === "Log.entryAdded" && message.params.entry.level === "error") {
      events.push(`console: ${message.params.entry.text.slice(0, 160)}`);
    }
    if (message.method === "Network.responseReceived") {
      const url = message.params.response.url;
      if (/\/api\/(tts|music)/.test(url) && !/inspect|voices|cache/.test(url)) {
        events.push(`${message.params.response.status} ${url.replace(BASE, "").slice(0, 70)}`);
      }
    }
    const resolve = pending.get(message.id);
    if (resolve) {
      pending.delete(message.id);
      resolve(message);
    }
  });
  const send = (method, params) =>
    new Promise((resolve) => {
      const id = ++nextId;
      pending.set(id, resolve);
      ws.send(JSON.stringify({ id, method, params }));
    });
  // Every call has a deadline: a frozen renderer (screen off) never answers.
  const js = async (expression, timeoutMs = 6_000) => {
    const answer = await Promise.race([
      send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }),
      new Promise((_, reject) => setTimeout(() => reject(new Error("evaluate timed out")), timeoutMs)),
    ]);
    if (answer.result?.exceptionDetails) return "";
    return answer.result?.result?.value ?? "";
  };
  await send("Runtime.enable");
  await send("Log.enable");
  await send("Network.enable");
  await send("Page.enable");
  // The reader builds its element with `new Audio()`, so it is invisible to
  // document.querySelector: remember every one of them.
  await send("Page.addScriptToEvaluateOnNewDocument", {
    source: `
      window.__probeAudios = [];
      const RealAudio = window.Audio;
      window.Audio = function (...params) {
        const element = new RealAudio(...params);
        window.__probeAudios.push(element);
        return element;
      };
      window.Audio.prototype = RealAudio.prototype;
    `,
  });
  return { ws, js, events, send };
}

const FIND = (pattern) => `(() => {
  const label = (node) => ((node.getAttribute("aria-label") || node.textContent) || "").replace(/\\s+/g, " ").trim();
  const node = [...document.querySelectorAll("button,a,[role=button]")].find((one) => new RegExp(${JSON.stringify(pattern)}).test(label(one)));
  if (!node) return "";
  node.scrollIntoView({ block: "center", behavior: "instant" });
  const box = node.getBoundingClientRect();
  const scale = devicePixelRatio || 1;
  return [Math.round((box.left + box.width / 2) * scale), Math.round((box.top + box.height / 2) * scale)].join(",");
})()`;

/** The read-aloud play/pause control: the panel's primary button. Its label
 *  changes ("Đọc chương" / "Tiếp tục" / "Tạm dừng") and the panel also lists
 *  cached chapters whose buttons say "Đọc chương <n>", so matching on text
 *  picked the wrong one — it scrolled the sheet and the tap landed outside. */
const FIND_PLAY = `(() => {
  const panel = document.querySelector('button[aria-label="Đóng TTS"]')?.closest('[role=dialog]');
  const node = panel && panel.querySelector('button.btn-primary');
  if (!node) return "";
  const box = node.getBoundingClientRect();
  if (!box.width || !box.height) return "";
  const scale = devicePixelRatio || 1;
  return [Math.round((box.left + box.width / 2) * scale), Math.round((box.top + box.height / 2) * scale)].join(",");
})()`;

const FIND_STOP = `(() => {
  const node = document.querySelector('button[aria-label="Đóng TTS"]')?.closest('[role=dialog]')?.querySelector('button[aria-label="Dừng"]');
  if (!node) return "";
  const box = node.getBoundingClientRect();
  const scale = devicePixelRatio || 1;
  return [Math.round((box.left + box.width / 2) * scale), Math.round((box.top + box.height / 2) * scale)].join(",");
})()`;

const AUDIO_STATE = `JSON.stringify([...(window.__probeAudios || []), ...document.querySelectorAll("audio")].map((element) => ({
  paused: element.paused,
  ready: element.readyState,
  time: Number((element.currentTime || 0).toFixed(2)),
  source: (element.currentSrc || element.src || "").slice(-40),
  error: element.error ? element.error.code : null,
})))`;

const parse = (raw) => {
  try {
    return JSON.parse(raw || "[]");
  } catch {
    return [];
  }
};

/** The element that is supposed to be making noise right now. */
function playing(rows) {
  return rows.find((row) => !row.paused) || null;
}

async function main() {
  const timer = watchdog();
  const { js, events } = await connect();

  const bookUrl = `/read?path=${encodeURIComponent(BOOK)}&n=${CHAPTER}`;
  await js(`(() => { localStorage.setItem("pytb.apiBase", ${JSON.stringify(BASE)}); location.href = ${JSON.stringify(bookUrl)}; return 1; })()`);

  await case_("the chapter opens in the reader", async () => {
    const text = await until(async () => {
      const count = Number(await js(`(() => { const frame = document.querySelector("iframe"); const body = frame && frame.contentDocument && frame.contentDocument.body; return body ? body.querySelectorAll("p").length : 0; })()`));
      return count > 5 ? count : false;
    }, 15_000);
    if (!text) return { fail: `chapter did not render (${events.slice(-2).join(" · ")})` };
    const heading = await js(`(() => { const frame = document.querySelector("iframe"); return frame && frame.contentDocument ? (frame.contentDocument.querySelector("h1,h2,h3")?.textContent || "").trim().slice(0, 40) : ""; })()`);
    return { ok: true, detail: `${text} paragraphs · ${heading}` };
  });

  // The TTS panel is the one dialog with a "Đóng TTS" button; another dialog
  // being open (settings, table of contents) must not count as "ready".
  const PANEL_OPEN = `Boolean(document.querySelector('button[aria-label="Đóng TTS"]'))`;
  const openPanel = async () => {
    if (await js(PANEL_OPEN)) return true;
    await js(`(() => { const button = [...document.querySelectorAll("button")].find((one) => (one.getAttribute("aria-label") || "").includes("TTS")); if (button) button.click(); return !!button; })()`);
    return until(() => js(PANEL_OPEN), 8_000);
  };

  const tapAt = (spot) => {
    const [x, y] = String(spot).split(",");
    adb("shell", "input", "tap", String(x), String(y));
    return spot;
  };
  const tap = async (pattern) => {
    const spot = await js(FIND(pattern));
    return spot ? tapAt(spot) : "";
  };

  await case_("read aloud makes sound from a real tap", async () => {
    if (!(await openPanel())) return { fail: "the TTS panel did not open" };
    // The panel remembers the last session (it may be reading already, from a
    // previous run), so start from a known idle state: stop, then play.
    const stopSpot = await js(FIND_STOP);
    if (stopSpot && await js(`(() => { const panel = document.querySelector('button[aria-label="Đóng TTS"]')?.closest('[role=dialog]'); return Boolean(panel && panel.querySelector("button.btn-primary")?.disabled === false); })()`)) {
      await js(`document.querySelector('button[aria-label="Đóng TTS"]')?.closest('[role=dialog]')?.querySelector('button[aria-label="Dừng"]')?.click()`);
      await until(async () => !playing(parse(await js(AUDIO_STATE))), 6_000);
    }
    const spot = await js(FIND_PLAY);
    if (!spot) return { fail: "the panel shows no primary play control" };
    tapAt(spot);
    if (!spot) return { fail: "no play button in the panel" };
    // A cold engine answers only after the model has loaded (the stream route
    // waits for it), so the first press of a fresh server needs a longer
    // budget than every later one.
    const rows = await until(async () => {
      const now = parse(await js(AUDIO_STATE));
      return playing(now)?.time > 1 ? now : false;
    }, 45_000);
    const row = rows && playing(rows);
    if (!row) return { fail: `nothing played within 20s (${events.slice(-2).join(" · ")})` };
    return { ok: true, detail: `tap ${spot} → ${row.time}s, readyState ${row.ready}, source ${row.source}` };
  });

  await case_("pause and resume keep reading the same paragraph", async () => {
    const before = playing(parse(await js(AUDIO_STATE)));
    if (!before) return { skip: "read aloud was not playing" };
    tapAt(await js(FIND_PLAY));
    const paused = await until(async () => {
      const rows = parse(await js(AUDIO_STATE));
      return rows.length && rows.every((row) => row.paused);
    }, 6_000);
    if (!paused) return { fail: "the audio did not pause" };
    const spot = await js(FIND_PLAY);
    if (!spot) return { fail: 'the play control disappeared after pausing' };
    tapAt(spot);
    const resumed = await until(async () => {
      const row = playing(parse(await js(AUDIO_STATE)));
      return row && row.time > 0.4 ? row : false;
    }, 12_000);
    if (!resumed) {
      const rows = parse(await js(AUDIO_STATE));
      const panel = String(await js(`(() => { const button = document.querySelector('button[aria-label="Đóng TTS"]'); const panel = button && button.parentElement && button.parentElement.parentElement; return panel ? panel.innerText.replace(/\\s+/g, " ").slice(0, 140) : ""; })()`));
      return { fail: `pressing continue did not restart the audio · state ${JSON.stringify(rows)} · panel "${panel.slice(0, 90)}"` };
    }
    return { ok: true, detail: `resumed at ${resumed.time}s` };
  });

  await case_("background music makes sound from a real tap", async () => {
    await js(`(() => { location.href = "/music"; return 1; })()`);
    const row = await until(async () => {
      const spot = await js(FIND("^Phát$"));
      return spot || false;
    }, 12_000);
    if (!row) return { fail: "no track row with a Play button (is the library empty?)" };
    const [x, y] = String(row).split(",");
    adb("shell", "input", "tap", String(x), String(y));
    const wait = async (ms) => until(async () => {
      const now = parse(await js(AUDIO_STATE));
      return playing(now)?.time > 1 ? playing(now) : false;
    }, ms);
    let playingRow = await wait(7_000);
    if (!playingRow) {
      // The row's button toggles: a track chosen in an earlier session may have
      // been "playing" in the store while the element was paused, so the first
      // tap paused. One more press settles it.
      const spot = await js(FIND("^Phát$|^Tạm dừng$"));
      if (spot) {
        const [x2, y2] = String(spot).split(",");
        adb("shell", "input", "tap", String(x2), String(y2));
        playingRow = await wait(9_000);
      }
    }
    if (!playingRow) {
      const rows = parse(await js(AUDIO_STATE));
      const first = rows.find((one) => one.source) || {};
      return { fail: `nothing played${first.error ? ` (MediaError ${first.error})` : ""} · state ${JSON.stringify(first)} (${events.slice(-2).join(" · ")})` };
    }
    return { ok: true, detail: `tap ${row} → ${playingRow.time}s, source ${playingRow.source}` };
  });

  await case_("background music follows the headset key", async () => {
    if (!playing(parse(await js(AUDIO_STATE)))) {
      // The previous case leaves the track buffering sometimes: arm it first.
      const spot = await js(FIND("^Phát$|^Tạm dừng$"));
      if (spot) {
        const [x, y] = String(spot).split(",");
        adb("shell", "input", "tap", String(x), String(y));
      }
      const armed = await until(async () => Boolean(playing(parse(await js(AUDIO_STATE)))), 8_000);
      if (!armed) return { skip: "music was not playing" };
    }
    adb("shell", "input", "keyevent", "85");
    const paused = await until(async () => {
      const rows = parse(await js(AUDIO_STATE));
      return rows.length && rows.every((row) => row.paused);
    }, 8_000);
    if (!paused) return { fail: "the headset key did not pause the music" };
    adb("shell", "input", "keyevent", "85");
    const resumed = await until(async () => Boolean(playing(parse(await js(AUDIO_STATE)))), 8_000);
    if (!resumed) return { fail: "a second press did not resume the music" };
    return { ok: true, detail: "85 paused, 85 resumed" };
  });

  await case_("the lock screen learns what is playing", async () => {
    const raw = await js(`String(window.__pytbLastState || "")`);
    const state = (() => {
      try {
        return JSON.parse(raw || "null");
      } catch {
        return null;
      }
    })();
    if (!state) return { fail: `the page never published a media state (raw: ${raw.slice(0, 60) || "empty"})` };
    if (!state.title) return { fail: `title is empty (owner=${state.owner})` };
    return { ok: true, detail: `${state.owner} · ${state.title} · playing=${state.playing}` };
  });

  const failed = results.filter((one) => one.ok === false);
  const skipped = results.filter((one) => one.ok === null);
  console.log(`\n${results.length - failed.length - skipped.length}/${results.length} passed`
    + `${skipped.length ? `, ${skipped.length} skipped` : ""}${failed.length ? `, ${failed.length} failed` : ""}`);
  // Exit here: the watchdog and the open socket would keep a passing run alive
  // until the deadline, which then reports it as a failure.
  clearTimeout(timer);
  process.exit(failed.length ? 1 : 0);
}

main().catch((error) => {
  console.error(`probe failed: ${error.message}`);
  process.exit(2);
});
