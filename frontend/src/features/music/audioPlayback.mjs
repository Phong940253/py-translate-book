import { apiBase, apiUrl } from "../../lib/apiBase.mjs";

/** Absolute URL for a track file.

    The app shell serves the UI from `https://localhost`, so a relative track
    path was resolved against Capacitor's own asset server instead of Flask:
    the element got a 206 with foreign bytes and answered MEDIA_ERR_SRC_NOT_
    SUPPORTED (code 4) — the music looked like it started and stayed silent.
    `apiUrl` is a no-op in the browser build, where the page is the server. */
export function trackSource(url) {
  return apiUrl(url);
}

/** Cross-origin media has to opt into CORS before Web Audio may read it; the
    background router connects the element to an AudioContext, and without this
    a LAN track would play as pure silence. */
export function trackNeedsCors() {
  return Boolean(apiBase());
}

/** How a track has to reach the element.

    A page served over https may not load an http media element at all — Chrome
    blocks it and the element reports MEDIA_ERR_SRC_NOT_SUPPORTED (4), so the
    app shell has to fetch the file (a CORS-enabled request, which is allowed)
    and hand the element a same-origin blob. "direct" is the browser build,
    where the page and the files share an origin. */
export function trackLoadKind() {
  return apiBase() ? "fetch" : "direct";
}

export async function loadTrackSrc(url) {
  const src = trackSource(url);
  if (trackLoadKind() === "direct") return src;
  const response = await fetch(src);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return URL.createObjectURL(await response.blob());
}

export function releaseTrackSrc(src) {
  if (src && src.startsWith("blob:")) URL.revokeObjectURL(src);
}

export function canStartPlayback(requested, activeTrackId, eventTrackId, readyState) {
  return requested && activeTrackId === eventTrackId && readyState >= 3;
}

export function classifyPlaybackError(error) {
  if (error instanceof DOMException && error.name === "AbortError") return "ignore";
  if (error instanceof DOMException && error.name === "NotAllowedError") return "pause";
  return "retry";
}

export function playbackEndAction(mode) {
  if (mode === "one") return "native";
  if (mode === "all") return "next";
  return "stop";
}

export function shouldResetPendingPlayback(previousTrackId, nextTrackId) {
  return Boolean(previousTrackId && nextTrackId && previousTrackId !== nextTrackId);
}

export function clampVolume(value) {
  return Math.min(1, Math.max(0, Number.isFinite(value) ? value : 0));
}

export function createPlaybackSession(media, getState, onBlocked, options = {}) {
  const retryDelay = options.retryDelay ?? 120;
  let token = 0;
  let timer = null;
  let pending = null;

  function stop() {
    token += 1;
    if (timer !== null) clearTimeout(timer);
    timer = null;
    pending = null;
    media.pause();
  }

  function play(trackId) {
    stop();
    const session = ++token;
    const attempt = () => {
      if (session !== token || !getState().playing || getState().trackId !== trackId) return;
      if (media.readyState < 3 || !media.paused || pending) return;
      const request = media.play();
      pending = request;
      request.catch((error) => {
        if (session !== token) return;
        const action = classifyPlaybackError(error);
        if (action === "pause") onBlocked();
        if (action === "retry") timer = setTimeout(attempt, retryDelay);
      }).finally(() => {
        if (pending === request) pending = null;
      });
    };
    const retry = () => {
      if (session === token) {
        if (timer !== null) clearTimeout(timer);
        timer = setTimeout(attempt, retryDelay);
      }
    };
    media.addEventListener("loadeddata", attempt);
    media.addEventListener("canplay", attempt);
    media.addEventListener("canplaythrough", attempt);
    media.addEventListener("error", retry);
    media.addEventListener("stalled", retry);
    attempt();
    return () => {
      if (session !== token) return;
      media.removeEventListener("loadeddata", attempt);
      media.removeEventListener("canplay", attempt);
      media.removeEventListener("canplaythrough", attempt);
      media.removeEventListener("error", retry);
      media.removeEventListener("stalled", retry);
      stop();
    };
  }

  return { play, stop };
}
