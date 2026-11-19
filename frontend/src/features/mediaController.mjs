const sources = new Map();
const pausedByHardware = new Set();

/** One document has exactly one `navigator.mediaSession`. Every audio feature
 *  (background music, read-aloud) would otherwise fight over its metadata and
 *  its hardware buttons: `setActionHandler` is last-writer-wins, so the loser
 *  silently loses its notification text or its next/previous keys.
 *
 *  Owners claim the session with a priority; the highest priority wins and a
 *  lower one takes over as soon as the higher releases. There is a single
 *  writer, so nothing flickers. */
const DEFAULT_PRIORITY = { tts: 20, bgm: 10 };
const owners = new Map();
let sequence = 0;
let appliedOwner = null;
let appliedSession = null;

const HANDLED_ACTIONS = ["nexttrack", "previoustrack", "seekforward", "seekbackward", "stop"];

function defaultSession() {
  try {
    return typeof navigator !== "undefined" && "mediaSession" in navigator ? navigator.mediaSession : null;
  } catch {
    return null;
  }
}

function metadataOf(meta) {
  if (!meta) return null;
  const Ctor = typeof MediaMetadata === "function" ? MediaMetadata : null;
  return Ctor ? new Ctor(meta) : meta;
}

function clearHandlers(session) {
  for (const action of HANDLED_ACTIONS) {
    try {
      session.setActionHandler(action, null);
    } catch {
      // The action is unsupported here; nothing to clear.
    }
  }
}

function topOwner() {
  let best = null;
  for (const [id, entry] of owners) {
    if (
      !best ||
      entry.priority > best.entry.priority ||
      (entry.priority === best.entry.priority && entry.seq > best.entry.seq)
    ) {
      best = { id, entry };
    }
  }
  return best;
}

function applyOwner(session) {
  if (!session) return;
  const best = topOwner();
  const switching = appliedOwner !== (best ? best.id : null) || appliedSession !== session;
  if (switching) clearHandlers(session);
  appliedSession = session;
  appliedOwner = best ? best.id : null;

  if (!best) {
    try {
      session.metadata = null;
    } catch {
      // Nothing to clear.
    }
    try {
      session.playbackState = "none";
    } catch {
      // Safari older than 15.4 has no playbackState.
    }
    return;
  }

  const { payload } = best.entry;
  if (payload.metadata) {
    try {
      session.metadata = metadataOf(payload.metadata);
    } catch {
      // A bad metadata object must not take the audio down with it.
    }
  }
  const handlers = { nexttrack: payload.next, previoustrack: payload.prev, seekforward: payload.seekForward, seekbackward: payload.seekBackward, stop: payload.stop };
  for (const [action, handler] of Object.entries(handlers)) {
    if (!handler) continue;
    try {
      session.setActionHandler(action, handler);
    } catch {
      // keep the other actions working even if one is unsupported
    }
  }
  if (payload.playbackState) {
    try {
      session.playbackState = payload.playbackState;
    } catch {
      // ignore
    }
  }
}

/** Take (or update) the media session for `id`. Returns a release function so a
 *  component can hand the session back on unmount. Payload:
 *  `{ metadata, next, prev, seekForward, seekBackward, stop, playbackState }`. */
export function claimMediaOwner(id, payload = {}, session = defaultSession()) {
  const priority = payload.priority ?? DEFAULT_PRIORITY[id] ?? 5;
  owners.set(id, { priority, payload, seq: (sequence += 1) });
  applyOwner(session);
  return () => releaseMediaOwner(id, session);
}

export function releaseMediaOwner(id, session = defaultSession()) {
  if (!owners.has(id)) return;
  owners.delete(id);
  applyOwner(session);
}

/** Update only the playback state of `id` (playing/paused) without releasing
 *  the session: releasing on every play→pause would blank the notification for
 *  a moment, which is exactly the flicker this module exists to prevent. */
export function setMediaOwnerPlaybackState(id, playbackState, session = defaultSession()) {
  if (!session || appliedOwner !== id) return;
  try {
    session.playbackState = playbackState;
  } catch {
    // Safari older than 15.4 has no playbackState.
  }
}

/** The id currently driving metadata/hardware buttons (tests + debugging). */
export function mediaOwner() {
  return appliedOwner;
}

export function registerMediaSource(id, source) {
  sources.set(id, source);
  return () => {
    sources.delete(id);
    pausedByHardware.delete(id);
  };
}

export function toggleAllMedia() {
  const playing = [...sources.entries()].filter(([, source]) => source.isPlaying());
  if (playing.length) {
    pausedByHardware.clear();
    for (const [id, source] of playing) {
      pausedByHardware.add(id);
      source.pause();
    }
    return "paused";
  }
  const resumable = [...pausedByHardware];
  pausedByHardware.clear();
  for (const id of resumable) sources.get(id)?.resume();
  return "resumed";
}

export function installMediaToggle() {
  if (!("mediaSession" in navigator)) return () => undefined;
  const handler = () => toggleAllMedia();
  navigator.mediaSession.setActionHandler("play", handler);
  navigator.mediaSession.setActionHandler("pause", handler);
  return () => {
    navigator.mediaSession.setActionHandler("play", null);
    navigator.mediaSession.setActionHandler("pause", null);
  };
}
