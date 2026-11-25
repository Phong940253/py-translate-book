/* Where the API lives. Empty means "same origin", which is how the browser
   app has always run. The Android build (Capacitor) serves the UI from
   `https://localhost` and the Flask server sits on the LAN, so every request
   has to be absolute there — one place decides that, and the service worker
   happily caches cross-origin responses (it sees the full URL either way).

   Kept dependency-free so `node --test` can exercise it. */

export const BASE_KEY = "pytb.apiBase";

/** The machine that runs the translation server. It has a static address on
    the home network, so the Android app can talk to it out of the box; a
    different address can still be saved in Settings. Applied only inside the
    app shell — the browser build must keep calling its own origin, or a
    laptop opening the LAN build would start proxying through this IP. */
export const NATIVE_DEFAULT_BASE = "http://192.168.1.96:5000";

let override = null;

/** Accept "192.168.1.96:5000", "http://host:5000/", "" — return a base URL
    without a trailing slash, or "" for same-origin. */
export function normalizeBase(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : `http://${raw}`;
  let url;
  try {
    url = new URL(withScheme);
  } catch {
    return "";
  }
  if (!url.host) return "";
  return `${url.protocol}//${url.host}`;
}

export function setApiBase(value) {
  override = normalizeBase(value);
  return override;
}

/** Where the app goes when no address was saved: the home server inside the
    app shell, its own origin in a browser. */
export function defaultBase() {
  return isNative() ? NATIVE_DEFAULT_BASE : "";
}

/** The stored server address, else the build's default; "" means same-origin. */
export function apiBase() {
  if (override !== null) return override || defaultBase();
  try {
    if (typeof localStorage !== "undefined") {
      const stored = normalizeBase(localStorage.getItem(BASE_KEY) || "");
      if (stored) return stored;
    }
  } catch {
    // private mode / quota: fall through to the default
  }
  return defaultBase();
}

export function saveApiBase(value) {
  const next = setApiBase(value);
  try {
    if (typeof localStorage !== "undefined") {
      localStorage.setItem(BASE_KEY, next);
    }
  } catch {
    // a base that cannot be stored still works for this session
  }
  return next;
}

/** Absolute URL for a path the app already builds (every one of them starts
    with a slash and names an API route); unchanged when no base is set. */
export function apiUrl(path) {
  const p = String(path || "");
  if (!p.startsWith("/")) return p;
  const base = apiBase();
  return base ? base + p : p;
}

/** Running inside the Android/iOS shell (Capacitor injects this global). */
export function isNative() {
  try {
    return Boolean(globalThis.window?.Capacitor?.isNativePlatform?.());
  } catch {
    return false;
  }
}

/** The app ships its own bundle, so with no server address every request
    would go to the phone itself: send the user to Settings first. */
export function needsServer() {
  return isNative() && !apiBase();
}
