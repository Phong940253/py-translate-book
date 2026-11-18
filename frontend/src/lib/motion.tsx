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
import { useEffect, useState } from "react";
import { LazyMotion } from "motion/react";
import { EXIT_GRACE_MS } from "./motionTokens";

const loadFeatures = () =>
  import("./motion-features").then((module) => module.default);

export function MotionProvider({ children }: { children: React.ReactNode }) {
  return (
    <LazyMotion features={loadFeatures} strict>
      {children}
    </LazyMotion>
  );
}

/**
 * `prefers-reduced-motion` without importing the library's hook.
 *
 * Components need this answer synchronously (before the async feature bundle
 * arrives) and it is one `matchMedia` call, so it lives here instead of pulling
 * `useReducedMotion` from `motion/react` into every module that animates.
 * Listens for the change: turning on "reduce motion" in the OS takes effect
 * without a reload.
 */
export function useReducedMotionPref(): boolean {
  const query = "(prefers-reduced-motion: reduce)";
  const [reduce, setReduce] = useState(
    () => typeof window !== "undefined" && window.matchMedia(query).matches,
  );
  useEffect(() => {
    const media = window.matchMedia(query);
    const onChange = () => setReduce(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);
  return reduce;
}

/**
 * Keep a node mounted for the whole length of its exit animation.
 *
 * `AnimatePresence` cannot do this job here: its child is `Dialog.Portal` /
 * `Dialog.Content`, which are not motion components, so motion reports the exit
 * as "complete" on the first frame and Radix unmounts instantly. Driving it from
 * `onAnimationComplete` instead is also unreliable — that callback also fires
 * when an interrupted *entrance* finishes, which can land right after a close and
 * cancel the exit.
 *
 * So the timer is the animation's own duration, taken from the same tokens the
 * animation uses (`motionTokens`), not a hand-picked number that drifts from the
 * CSS. `EXIT_GRACE_MS` covers the frame or two between React committing the new
 * target and the browser starting the transition.
 */
export function useExitVisible(open: boolean, durationMs: number): { shown: boolean } {
  const [visible, setVisible] = useState(open);
  useEffect(() => {
    if (open) {
      setVisible(true);
      return;
    }
    if (!visible) return;
    const timer = window.setTimeout(() => setVisible(false), Math.max(0, durationMs) + EXIT_GRACE_MS);
    return () => window.clearTimeout(timer);
  }, [open, visible, durationMs]);
  return { shown: visible };
}
