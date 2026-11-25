export type MediaPayload = {
  priority?: number;
  metadata?: { title?: string; artist?: string; album?: string } | null;
  next?: (() => void) | null;
  prev?: (() => void) | null;
  seekForward?: (() => void) | null;
  seekBackward?: (() => void) | null;
  stop?: (() => void) | null;
  playbackState?: "none" | "paused" | "playing";
};

export function claimMediaOwner(id: string, payload?: MediaPayload): () => void;
export function releaseMediaOwner(id: string): void;
export function mediaOwner(): string | null;
export function setMediaOwnerPlaybackState(id: string, playbackState: "none" | "paused" | "playing"): void;

export function registerMediaSource(
  id: string,
  source: { isPlaying: () => boolean; pause: () => void; resume: () => void },
): () => void;
export function toggleAllMedia(): "paused" | "resumed";
export function installMediaToggle(): () => void;

export type MediaSnapshot = {
  owner: string | null;
  title: string;
  artist: string;
  album: string;
  playing: boolean;
  hasNext: boolean;
  hasPrev: boolean;
};

export function onMediaChange(listener: () => void): () => void;
export function mediaSnapshot(): MediaSnapshot;
export function handleMediaKey(action: string): string;
