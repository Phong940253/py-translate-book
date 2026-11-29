// Does the phone keep reading when the page follows the service into the next
// chapter? Everything else can be faked in a browser; this cannot.
//
// The bug being pinned down (1.14): the chapter and the highlight appeared on
// screen and the audio died a second later, because "follow" used to stop the
// service and replay the chapter. So the probe starts a real native session,
// emulates the queue advance by asking the service for the next chapter, and
// then watches the playhead — if the voice stops, the playhead stops.
import { execFileSync } from "node:child_process";

const ADB = "F:/android/sdk/platform-tools/adb.exe";
const BOOK = process.env.PROBE_BOOK
  || "var/books/重生之邻家双子初长成.epub.translated.epub";
const FROM = Number(process.env.PROBE_CHAPTER || 673);
const NEXT = FROM + 1;
// Rendering a cold chapter is part of a real advance, and it is slow.
const DEADLINE_MS = 600000;

const watchdog = setTimeout(() => {
  console.log(`FAILED: nothing finished within ${DEADLINE_MS / 1000}s`);
  process.exit(9);
}, DEADLINE_MS);

const adb = (...rest) => execFileSync(ADB, rest, { encoding: "utf8", timeout: 20000 });
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const startedPlayers = () => adb("shell", "dumpsys", "audio").split(/\r?\n/)
  .filter((line) => line.includes("state:started")).length;

async function connect() {
  const socket = adb("shell", "cat", "/proc/net/unix").match(/webview_devtools_remote_\d+/);
  if (!socket) throw new Error("no debuggable WebView: is the app running (debug build)?");
  adb("forward", "tcp:9333", `localabstract:${socket[0]}`);
  const targets = await (await fetch("http://127.0.0.1:9333/json")).json();
  // The devtools list can still hold a page from a previous install; driving
  // that one measures the wrong build (it reported an asset hash two builds
  // old). Always talk to the app's own page.
  const pages = targets.filter((item) => item.type === "page");
  const target = pages.find((item) => /localhost/.test(item.url || "")) || pages.pop();
  console.log(`page ${target?.url || "(none)"}`);
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  let id = 0;
  const pending = new Map();
  ws.addEventListener("message", (event) => {
    const data = JSON.parse(event.data);
    const done = pending.get(data.id);
    if (done) {
      pending.delete(data.id);
      done(data.result?.result?.value ?? data.result);
    }
  });
  // Bounded, always: a frozen WebView never answers.
  const js = (expression, timeoutMs = 8000) => Promise.race([
    new Promise((resolve) => {
      const callId = (id += 1);
      pending.set(callId, resolve);
      ws.send(JSON.stringify({ id: callId, method: "Runtime.evaluate",
        params: { expression, returnByValue: true, awaitPromise: true } }));
    }),
    new Promise((resolve) => setTimeout(() => resolve("__timeout__"), timeoutMs)),
  ]);
  return { js, close: () => ws.close() };
}

// The service downloads over HTTP itself, so the URL has to be absolute: the
// page's own base (Cài đặt → Máy chủ), exactly like `apiUrl()` builds it.
let base = "";
let voice = "Ngọc Huyền";
const audioUrl = (chapter) => `${base}/api/tts/chapter-audio?path=${encodeURIComponent(BOOK)}`
  + `&n=${chapter}&voice=${encodeURIComponent(voice)}`;

const { js, close } = await connect();
const failures = [];

const conf = JSON.parse(await js(`JSON.stringify({
  base: (() => { try { return localStorage.getItem("pytb.apiBase") || ""; } catch { return ""; } })(),
  voice: (() => { try { return localStorage.getItem("v2.tts.voice") || ""; } catch { return ""; } })(),
})`));
// A fresh install has no stored base; the app then uses the LAN default.
base = String(conf.base || process.env.PROBE_BASE || "http://192.168.1.96:5000")
  .replace(/\/$/, "");
if (conf.voice) voice = conf.voice;
console.log(`server ${base} voice ${voice}`);

// Android restores the previous app data on reinstall (`allowBackup`), so the
// WebView can come back with a *service-worker cached shell from an older
// build*: the page then runs code that predates the fix and every measurement
// is about the wrong bundle. Drop the shell before touching anything.
await js(`(async () => {
  for (const registration of await navigator.serviceWorker.getRegistrations()) {
    await registration.unregister();
  }
  for (const key of await caches.keys()) await caches.delete(key);
  return "cleared";
})()`, 20000);
await js("location.reload(); 1", 4000);
await wait(4000);

// The reader has to actually be on the chapter this probe tests: a real
// navigation (React Router owns the URL, `replaceState` from here does nothing)
// and then wait for the chapter document itself.
await js(`location.href = "/read?path=" + encodeURIComponent(${JSON.stringify(BOOK)})
  + "&n=" + ${JSON.stringify(String(FROM))}; 1`, 4000);
let onChapter = null;
for (let attempt = 0; attempt < 30; attempt += 1) {
  await wait(500);
  const heading = await js(`(() => {
    const frame = document.querySelector("iframe");
    return (frame?.contentDocument?.querySelector("h2")?.textContent || "").slice(0, 40);
  })()`);
  if (typeof heading === "string" && heading.length > 0) {
    onChapter = heading;
    break;
  }
}
console.log(`reader on: ${onChapter || "(none)"}`);
// The reader restores the saved position even when the URL names a chapter, so
// the chapter under test is the one it settled on — read from the URL, which the
// reader keeps in step with the chapter (a heading can be a note, not "Chương N").
const chapterFromUrl = async () => {
  const raw = await js("location.search");
  if (typeof raw !== "string") return 0;
  const parsed = Number(new URLSearchParams(raw).get("n") || 0);
  return Number.isInteger(parsed) ? parsed : 0;
};
let pageNumber = await chapterFromUrl();
if (!(pageNumber > 0)) {
  const fromHeading = Number((/(\d+)/.exec(String(onChapter || "")) || [])[1]);
  pageNumber = Number.isInteger(fromHeading) ? fromHeading : 0;
}
if (!(pageNumber > 0)) {
  console.log("FAILED: could not read the chapter number from the page");
  close();
  clearTimeout(watchdog);
  process.exit(1);
}

// Walk to a chapter whose audio is already cached, using the reader's own
// chapter buttons (both ways: the URL updates a moment after the click, so a
// forward-only walk overshoots). The probe must not be limited to whatever
// chapter the saved position happens to be on.
for (let click = 0; pageNumber !== FROM && click < 30; click += 1) {
  const label = pageNumber < FROM ? "Chương sau" : "Chương trước";
  const step = await js(`(() => {
    const button = [...document.querySelectorAll("button")]
      .find((b) => (b.getAttribute("aria-label") || "") === ${JSON.stringify(label)});
    if (!button || button.disabled) return "no button";
    button.click();
    return "clicked";
  })()`);
  if (step !== "clicked") {
    console.log(`  (${label}: ${step})`);
    break;
  }
  await wait(1400);
  const now = await chapterFromUrl();
  if (now > 0) pageNumber = now;
}
console.log(`walked to chapter ${pageNumber}`);
const PAGE_FROM = pageNumber;
const PAGE_NEXT = pageNumber + 1;

// The chapter has to exist on the server before the advance is emulated:
// asking the service for a chapter nobody rendered makes the service skip it
// and stop, which is a probe artefact and looks exactly like the bug.
const metaOf = async (chapter) => {
  const url = `${base}/api/tts/chapter-audio?path=${encodeURIComponent(BOOK)}`
    + `&n=${chapter}&voice=${encodeURIComponent(voice)}&meta=1`;
  try {
    const response = await fetch(url);
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
};
for (const chapter of [PAGE_FROM, PAGE_NEXT]) {
  if (await metaOf(chapter)) {
    console.log(`chapter ${chapter}: cached`);
    continue;
  }
  console.log(`chapter ${chapter}: asking the server to render it`);
  await fetch(`${base}/api/tts/cache/start`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: BOOK, ch: chapter, chapters: 1, voice }),
  }).catch(() => {});
  let ready = false;
  for (let attempt = 0; attempt < 60; attempt += 1) {
    await wait(3000);
    if (attempt % 10 === 9) console.log(`  …still rendering (${(attempt + 1) * 3}s)`);
    if (await metaOf(chapter)) {
      ready = true;
      break;
    }
  }
  if (!ready) {
    console.log(`FAILED: chapter ${chapter} was never rendered`);
    close();
    clearTimeout(watchdog);
    process.exit(1);
  }
  console.log(`chapter ${chapter}: rendered`);
}
if (!onChapter) {
  console.log("FAILED: the reader page never rendered a chapter");
  close();
  clearTimeout(watchdog);
  process.exit(1);
}

// Start the session the way the reader does — press its own button — so the
// page owns the session, exactly like the reported case. Asking the bridge
// directly leaves the page in "nothing is playing" state and it stops the
// service on the next render.
const clickLabel = (label) => js(`(() => {
  const button = [...document.querySelectorAll("button")]
    .find((node) => (node.getAttribute("aria-label") || node.textContent.trim()).includes(${JSON.stringify(label)}));
  if (!button) return "missing";
  button.click();
  return "ok";
})()`);
await clickLabel("Đọc aloud");
await wait(800);
for (const label of ["Đọc chương", "Tiếp tục"]) {
  if ((await clickLabel(label)) === "ok") {
    console.log(`start: pressed ${label}`);
    break;
  }
}

let playing = null;
// A chapter the server has not rendered yet is prepared on demand, which can
// take a while on a cold engine; the deadline above is the real cap.
for (let attempt = 0; attempt < 120; attempt += 1) {
  await wait(500);
  const state = await js("PytbAudio ? PytbAudio.state() : ''");
  if (typeof state === "string" && state) {
    const parsed = JSON.parse(state);
    if (parsed.error) console.log(`  service error: ${parsed.error}`);
    if (parsed.playing) {
      playing = parsed;
      break;
    }
  }
  if (attempt % 10 === 9) console.log(`  waiting for the session (${(attempt + 1) / 2}s)`);
  // A fresh install has no session to resume; press the panel's play button
  // again rather than waiting out the whole deadline.
  if (attempt === 30 || attempt === 60) {
    for (const label of ["Đọc chương", "Tiếp tục", "Đọc aloud"]) {
      if ((await clickLabel(label)) === "ok") {
        console.log(`  pressed ${label} again`);
        break;
      }
    }
  }
}
if (!playing) {
  console.log("FAILED: the session never started (is the chapter cached on the server?)");
  close();
  clearTimeout(watchdog);
  process.exit(1);
}
console.log(`playing chapter ${playing.chapter} at ${playing.position.toFixed(1)}s`);

// Emulate the queue advance: the service moves to the next chapter by itself
// while the page still shows this one.
await js(`(() => {
  PytbAudio.play(${JSON.stringify(audioUrl(PAGE_NEXT))}, "Chương ${PAGE_NEXT}", "", ${PAGE_NEXT}, 1, 0, "[]");
  return "asked next";
})()`);
await wait(2500);

const samples = [];
for (let step = 0; step < 8; step += 1) {
  const state = JSON.parse(await js("PytbAudio.state()"));
  const shown = await js(`(() => {
    const frame = document.querySelector("iframe");
    const heading = frame?.contentDocument?.querySelector("h2")?.textContent || "";
    const band = frame?.contentDocument?.querySelector(".rd-tts-active")?.textContent || "";
    const sent = frame?.contentDocument?.querySelector(".rd-tts-sent")?.textContent || "";
    return JSON.stringify({ heading, band, sent, search: location.search });
  })()`);
  const parsed = shown === "__timeout__" ? {} : JSON.parse(shown);
  samples.push({ step, chapter: state.chapter, position: Math.round(state.position * 10) / 10,
    playing: state.playing, active: state.active, ...parsed });
  console.log(`t+${(step + 1) * 1000}ms: chapter ${state.chapter} ${state.position.toFixed(1)}s`
    + ` playing=${state.playing} | n=${(new URLSearchParams((parsed.search || "").replace(/^\?/, "")).get("n"))}`
    + ` screen ${String(parsed.heading || "?").slice(0, 20)}`
    + ` band=${JSON.stringify(parsed.band || "").slice(0, 40)}`);
  await wait(1000);
}

const last = samples[samples.length - 1];
const first = samples[0];
const shownChapters = samples.map((s) => Number(new URLSearchParams((s.search || "").replace(/^\?/, "")).get("n") || 0));
if (!shownChapters.includes(PAGE_NEXT)) {
  failures.push(`the page never showed chapter ${PAGE_NEXT} (url showed ${JSON.stringify(shownChapters)})`);
}
if (!samples.some((s) => (s.band || "").length > 0)) {
  failures.push("no paragraph was highlighted after following");
}
// The sentence inside the paragraph is its own mark (`rd-tts-sent`): a followed
// chapter used to come back with the band only, and the reader reported the
// segment highlight as missing.
const withSentence = samples.filter((s) => (s.sent || "").length > 0);
if (withSentence.length === 0) {
  failures.push("no sentence was highlighted after following (only the paragraph band)");
}
console.log(`sentence marks: ${withSentence.length}/${samples.length} samples`);
if (withSentence.length) console.log(`  last sentence: ${JSON.stringify(withSentence[withSentence.length - 1].sent)}`);
// Judge the chapter that was followed, not the end of the book: the last
// chapter has no successor, so the playhead legitimately stops there.
const atNext = samples.filter((sample) => sample.chapter === PAGE_NEXT);
if (atNext.length === 0) {
  failures.push(`the service never read chapter ${PAGE_NEXT}`);
} else {
  const head = atNext[0];
  const tail = atNext[atNext.length - 1];
  if (!head.playing) failures.push(`chapter ${PAGE_NEXT} never played`);
  if (!(tail.position > head.position)) {
    failures.push(`the playhead did not move in chapter ${PAGE_NEXT} (${head.position} -> ${tail.position})`);
  }
}
const players = startedPlayers();
if (players > 1) failures.push(`${players} audio players started at once`);

close();
clearTimeout(watchdog);
console.log(failures.length ? `FAILED:\n- ${failures.join("\n- ")}`
  : "ok: page follows the voice, the voice keeps reading");
process.exit(failures.length ? 1 : 0);
