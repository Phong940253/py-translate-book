import type { ServiceState } from "./followService.mjs";

export const MAX_FOLLOW_JUMP: number;
export function followTarget(
  state: ServiceState | null,
  pageChapter: number | null,
  total: number | null,
): number | null;
export function serviceSeconds(state: { position?: number; duration?: number } | null): number;
export const QUEUE_DEPTH: number;
export function queueAfter(chapter: number, total: number | null, depth?: number): number[];
export function adoptIndex(
  items: Array<{ i: number; start: number; dur: number }> | undefined,
  seconds: number,
): number;
