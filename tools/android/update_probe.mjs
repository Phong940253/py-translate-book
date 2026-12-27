// Exercise the in-app updater without waiting for the update sheet to exist.
//
// The bridge (`PytbUpdate`) is the whole mechanism: ask what is installed, fetch
// the published APK, verify it, then hand it to the system installer. The page
// has no UI for it yet, so this drives it through the WebView's devtools socket
// and reports the state transitions the bridge pushes back
// (`window.__pytbUpdateState`).
//
// Usage (app already open on the phone/emulator, server reachable from it):
//   node tools/android/update_probe.mjs                       # download + ask to install
//   node tools/android/update_probe.mjs --no-install          # download only
//   node tools/android/update_probe.mjs --base http://10.0.2.2:5062
//
// The install step opens Android's "Do you want to update this app?" dialog; it
// is not tapped from here (that is a real user decision), so the run ends by
// printing the dialog text and leaving it on screen.
import { execFileSync } from "node:child_process";

const ADB = process.env.ADB || "F:/android/sdk/platform-tools/adb.exe";
const args = process.argv.slice(2);
const option = (name, fallback) => {
  const index = args.indexOf(name);
  return index >= 0 && args[index + 1] ? args[index + 1] : fallback;
};
const BASE = option("--base", "http://10.0.2.2:5000").replace(/\/+$/, "");
const INSTALL = !args.includes("--no-install");

const adb = (...rest) => execFileSync(ADB, rest, { encoding: "utf8" });

async function page() {
  const socket = adb("shell", "cat", "/proc/net/unix").match(/webview_devtools_remote_\d+/);
  if (!socket) throw new Error("no debuggable WebView: is the app running?");
  adb("forward", "tcp:9333", `localabstract:${socket[0]}`);
  const targets = await (await fetch("http://127.0.0.1:9333/json")).json();
  const target = targets.filter((item) => item.type === "page").pop();
  if (!target) throw new Error("WebView has no page target");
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
    if (message.error) return settle(`CDP error: ${JSON.stringify(message.error)}`);
    const result = message.result || {};
    if (result.exceptionDetails) {
      return settle(`JS threw: ${result.exceptionDetails.exception?.description
        || result.exceptionDetails.text}`);
    }
    settle(result.result?.value ?? "");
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

const pageRef = await page();
const info = await pageRef.js("JSON.stringify(window.PytbUpdate ? JSON.parse(window.PytbUpdate.info()) : null)");
if (!info || info === "null") {
  pageRef.close();
  console.error("this build has no PytbUpdate bridge");
  process.exit(2);
}
const installed = JSON.parse(info);
console.log("installed:", installed.versionName, `(${installed.versionCode})`, "canInstall:", installed.canInstall);

// Ask from inside the page: `base` is the address *the phone* sees (10.0.2.2
// under the emulator), which this machine cannot reach.
const fetched = await pageRef.js(`fetch(${JSON.stringify(`${BASE}/api/app/version`)})
  .then((r) => r.text().then((t) => JSON.stringify({ status: r.status, body: t })))
  .catch((e) => JSON.stringify({ status: 0, body: String(e) }))`);
const answer = JSON.parse(fetched);
if (answer.status !== 200) {
  pageRef.close();
  console.error(`${BASE}/api/app/version -> ${answer.status} ${answer.body.slice(0, 120)}`);
  process.exit(3);
}
const release = JSON.parse(answer.body);
console.log("published:", release.versionName, `(${release.versionCode})`, release.size, "bytes");
if (release.versionCode !== null && installed.versionCode !== null
    && release.versionCode <= installed.versionCode) {
  console.log("nothing to do: the installed build is not older");
  pageRef.close();
  process.exit(0);
}

await pageRef.js(`(() => { window.__log = []; window.__pytbUpdateState = (s, d) => window.__log.push([s, d]); return 1; })()`);
const name = `py-translate-book-${release.versionName}.apk`;
await pageRef.js(`window.PytbUpdate.download(${JSON.stringify(`${BASE}${release.apk}`)},
  ${JSON.stringify(release.sha256)}, ${JSON.stringify(name)}), 1`);

const started = Date.now();
let final = null;
for (let attempt = 0; attempt < 80; attempt += 1) {
  await new Promise((resolve) => setTimeout(resolve, 500));
  const log = JSON.parse(await pageRef.js("JSON.stringify(window.__log || [])"));
  const last = log[log.length - 1];
  if (last && ["ready", "error", "permission"].includes(last[0])) {
    final = last;
    break;
  }
}
if (!final) {
  pageRef.close();
  console.error("download did not finish in 40 s");
  process.exit(4);
}
console.log("download:", final[0], final[1] || "-", `in ${Date.now() - started} ms`);
if (final[0] === "error") process.exitCode = 5;
if (final[0] === "ready" && INSTALL) {
  await pageRef.js(`window.PytbUpdate.install(${JSON.stringify(name)}), 1`);
  await new Promise((resolve) => setTimeout(resolve, 2500));
  console.log("install:", await pageRef.js("JSON.stringify((window.__log || []).slice(-1)[0] || null)"));
  console.log('the system dialog is on screen; tap "Update" to finish');
}
pageRef.close();
