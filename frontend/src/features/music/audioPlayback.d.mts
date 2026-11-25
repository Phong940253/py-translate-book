import type { LoopMode } from "./playerStore";

export type PlaybackErrorAction = "retry" | "pause" | "ignore";

export function trackSource(url: string): string;
export function trackNeedsCors(): boolean;
export function trackLoadKind(): "fetch" | "direct";
export async function loadTrackSrc(url: string): Promise<string>;
export function releaseTrackSrc(src: string | null): void;

export function canStartPlayback(
  requested: boolean,
  activeTrackId: string | null,
  eventTrackId: string,
  readyState: number,
): boolean;

export function classifyPlaybackError(error: unknown): PlaybackErrorAction;
export function playbackEndAction(mode: LoopMode): "native" | "next" | "stop";
export function shouldResetPendingPlayback(previousTrackId: string | null, nextTrackId: string | null): boolean;
export function clampVolume(value: number): number;
export function createPlaybackSession(
  media: {
    readyState: number;
    paused: boolean;
    play: () => Promise<void>;
    pause: () => void;
    addEventListener: (name: string, callback: () => void) => void;
    removeEventListener: (name: string, callback: () => void) => void;
  },
  getState: () => { playing: boolean; trackId: string | null },
  onBlocked: () => void,
  options?: { retryDelay?: number },
): { play: (trackId: string) => () => void; stop: () => void };
