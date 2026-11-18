/**
 * `LazyMotion` wrapper: one place that decides how motion is loaded.
 *
 * Rules this enforces (docs/ui-animations.md §2):
 * - components use `m` from `motion/react-m`, never `motion` — `strict` throws
 *   in development if something imports the pre-bundled component and silently
 *   costs 43 kB of entry chunk;
 * - the feature bundle (domAnimation) arrives from a separate async chunk after
 *   the first paint, so a cold visit does not wait for it.
 *
 * Renders children unchanged if the chunk never arrives: motion falls back to
 * the CSS transitions already in index.css, which is the same animation the app
 * had before, not a broken state.
 */
import { LazyMotion } from "motion/react";

const loadFeatures = () =>
  import("./motion-features").then((module) => module.default);

export function MotionProvider({ children }: { children: React.ReactNode }) {
  return (
    <LazyMotion features={loadFeatures} strict>
      {children}
    </LazyMotion>
  );
}
