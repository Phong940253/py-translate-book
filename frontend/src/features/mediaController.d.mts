export function registerMediaSource(
  id: string,
  source: { isPlaying: () => boolean; pause: () => void; resume: () => void },
): () => void;
export function toggleAllMedia(): "paused" | "resumed";
export function installMediaToggle(): () => void;
