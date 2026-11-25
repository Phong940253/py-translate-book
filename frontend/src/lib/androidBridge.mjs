/* The bridge Android's WebView does not give us for free.
 *
 * Two things work in a browser and do not work in the app shell:
 *
 * 1. Hardware media keys. Chrome owns a platform MediaSession and forwards
 *    headset/notification presses to `navigator.mediaSession`; a WebView does
 *    not — there is no session object outside the page. `MainActivity` keeps a
 *    `MediaSessionCompat` and calls `window.__pytbMediaKey(action)`, which lands
 *    here and is routed to whoever owns the page's session.
 * 2. Safe-area insets. `env(safe-area-inset-*)` is 0 in a WebView, so fixed
 *    bottom bars sat under the system navigation bar. The activity measures the
 *    real insets and writes `--safe-top` / `--safe-bottom` on the document.
 *
 * Everything is optional: with no `window.PytbMedia` (the browser build) this
 * module installs nothing and the page behaves exactly as before.
 */

import { handleMediaKey, mediaSnapshot, onMediaChange } from "../features/mediaController.mjs";

/**
 * @param {any} target `window`
 * @returns {() => void} undo
 */
export function installAndroidBridge(target = globalThis) {
  const native = target.PytbMedia;
  if (!native || typeof native.setState !== "function") return () => undefined;
  applyInsets(target, native);

  const publish = () => {
    const state = JSON.stringify(mediaSnapshot());
    // Kept for the emulator probe (and for debugging on a phone): the page has
    // no navigator.mediaSession in a WebView, so this string is the only
    // evidence of what the shell was told.
    target.__pytbLastState = state;
    try {
      native.setState(state);
    } catch {
      // A shell that cannot take the state must not break playback.
    }
  };

  const key = (action) => handleMediaKey(String(action || ""));
  target.__pytbMediaKey = key;
  const off = onMediaChange(publish);
  publish();

  return () => {
    off();
    if (target.__pytbMediaKey === key) delete target.__pytbMediaKey;
  };
}

/** Ask the shell how tall the system bars are and publish it as CSS custom
 *  properties. The activity also pushes on every inset change; this second path
 *  covers the first page load, when the push happens before the page exists. */
export function applyInsets(target = globalThis, native = target.PytbMedia) {
  if (!native || typeof native.insets !== "function") return "";
  let raw = "";
  try {
    raw = String(native.insets() || "");
  } catch {
    return "";
  }
  const [top, bottom] = raw.split(",").map((value) => Number.parseInt(value, 10) || 0);
  const doc = target.document;
  if (!doc || !doc.documentElement) return raw;
  doc.documentElement.style.setProperty("--safe-top", `${top}px`);
  doc.documentElement.style.setProperty("--safe-bottom", `${bottom}px`);
  // Same marker MainActivity's push path writes: the probe (and a human with
  // devtools) can tell "the shell measured the bars" from "nobody did".
  doc.documentElement.style.setProperty("--android-insets", `${top},${bottom}`);
  return raw;
}

/** Publish the session state once, without installing anything (tests). */
export function pushAndroidState(native) {
  if (!native || typeof native.setState !== "function") return "";
  const payload = JSON.stringify(mediaSnapshot());
  try {
    native.setState(payload);
  } catch {
    return "";
  }
  return payload;
}

/**
 * Fullscreen for the reader.
 *
 * A browser has the Fullscreen API; Android's WebView does not implement it, so
 * the button used to do nothing inside the app. There, "fullscreen" is hiding
 * the system bars, which only the native side can do — reach it through the
 * bridge and fall back to the API everywhere else.
 *
 * Returns the promise the caller should await, and whether anything happened.
 */
export function applyFullscreen(target, on, native = globalThis.PytbMedia) {
  if (native && typeof native.setFullscreen === "function") {
    native.setFullscreen(on ? "1" : "0");
    return { native: true };
  }
  setWebFullscreen(target, on);
  return { native: false };
}

function setWebFullscreen(target, on) {
  const doc = target?.ownerDocument ?? globalThis.document;
  if (!doc) return;
  if (on) {
    if (!doc.fullscreenElement) target.requestFullscreen?.()?.catch?.(() => {});
    return;
  }
  if (doc.fullscreenElement) doc.exitFullscreen?.()?.catch?.(() => {});
}
