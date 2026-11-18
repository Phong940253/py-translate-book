/**
 * The motion feature bundle, loaded after the first paint.
 *
 * `motion/react`'s own `motion` component ships every feature pre-bundled (~43 kB
 * min). The `m` component plus `LazyMotion` defers this file, which keeps the
 * entry chunk at ~5 kB of motion code instead of 43. This module exists so the
 * import is a separate chunk: bundlers inline a bare `import()` target only if it
 * is a literal, hence the default export.
 *
 * `domMax` (not `domAnimation`) because three surfaces need layout animation and
 * drag: the toast stack shifts up when a toast is dismissed, the library tab pill
 * slides between tabs via `layoutId`, and the reader sheets can be swiped away.
 * It is a few kB more in this deferred chunk and nothing in the entry chunk; add
 * more features only with a new measurement (docs/ui-animations.md §6).
 */
import { domMax } from "motion/react";

export default domMax;
