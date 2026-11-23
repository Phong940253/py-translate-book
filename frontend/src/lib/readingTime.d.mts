export const MAX_SECONDS_PER_TICK: number;
export const IDLE_LIMIT_MS: number;
export function creditSeconds(state: {
  now: number;
  tick: number;
  lastActivity: number;
  playing?: boolean;
}): number;
