/**
 * The motion feature bundle, loaded after the first paint.
 *
 * `motion/react`'s own `motion` component ships every feature pre-bundled (~43 kB
 * min). The `m` component plus `LazyMotion` defers this file, which keeps the
 * entry chunk at ~5 kB of motion code instead of 43. This module exists so the
 * import is a separate chunk: bundlers inline a bare `import()` target only if it
 * is a literal, hence the default export.
 *
 * Add a feature here (e.g. `domMax` for layout animation) only when a surface
 * needs it, and re-measure the entry chunk — docs/ui-animations.md §6.
 */
import { domAnimation } from "motion/react";

export default domAnimation;
