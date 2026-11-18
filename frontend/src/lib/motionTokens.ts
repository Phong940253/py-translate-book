/**
 * Motion tokens, in one place, for both languages of animation in this app.
 *
 * CSS and JS must not invent their own numbers: a dialog that leaves in 240 ms
 * in CSS and 180 ms in motion looks like two different products. `index.css`
 * defines the same values as custom properties (`--motion-fast` …), and these
 * constants are the JS side of that contract.
 *
 * Exit is deliberately ~30% shorter than enter: a slow exit is the most common
 * "the app feels laggy" complaint, and the user has already decided to leave.
 */
export const DURATION = {
  /** Hover and press feedback — must be under the 100 ms "instant" threshold. */
  fast: 0.12,
  /** Toast, crossfade, status change. */
  base: 0.18,
  /** Dialog and drawer. */
  slow: 0.24,
  /** Sheet that slides in from the bottom edge. */
  sheet: 0.28,
} as const;

/** Out-quint: fast start, long settle. Matches `--motion-ease` in index.css. */
export const EASE = [0.16, 1, 0.3, 1] as const;

/** Exit easing, only for elements leaving the screen. */
export const EASE_IN = [0.4, 0, 1, 1] as const;

/** Travel distances in px, so surfaces move by the same amount. */
export const DISTANCE = {
  /** Card or row entering a list. */
  nudge: 8,
  /** Sheet rising from the bottom edge. */
  sheet: 24,
  /** Side panel entering from the right. */
  panel: 320,
} as const;

/** Grid stagger is capped so a 24-card page never takes longer than this. */
export const STAGGER = 0.012;
export const STAGGER_MAX_ITEMS = 24;

/**
 * Slack added to an exit animation before its node is unmounted.
 *
 * Two frames is enough for React to commit the new target and the browser to
 * start the transition, and short enough that nobody sees a frozen panel.
 */
export const EXIT_GRACE_MS = 40;
