const sources = new Map();
const pausedByHardware = new Set();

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
