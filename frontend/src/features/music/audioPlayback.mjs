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
