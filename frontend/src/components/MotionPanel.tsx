import * as Dialog from "@radix-ui/react-dialog";
import * as m from "motion/react-m";
import { cn } from "../lib/cn";
import { useExitVisible, useReducedMotionPref } from "../lib/motion";
import { DURATION, EASE } from "../lib/motionTokens";

/**
 * Which way the panel comes from, and therefore which way it leaves.
 *
 * `right` is the reading-room side panel (toc/search/tts/annotations/settings),
 * `bottom` is the footnote sheet, `center` is the search box on a phone.
 */
export type PanelMotion = "right" | "left" | "center" | "bottom";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  modal?: boolean;
  overlayClassName?: string;
  contentClassName: string;
  testId?: string;
  motion?: PanelMotion;
  /** Swipe the panel away (bottom sheet / side panel). */
  drag?: boolean;
  children: React.ReactNode;
};

const VARIANTS: Record<PanelMotion, { axis: "x" | "y"; from: string }> = {
  right: { axis: "x", from: "100%" },
  left: { axis: "x", from: "-100%" },
  bottom: { axis: "y", from: "100%" },
  center: { axis: "x", from: "0%" },
};

/**
 * One dialog shell for every panel and sheet in the app.
 *
 * The seven reader panels used to repeat `Dialog.Root > Portal > Overlay > Content` and
 * a CSS `animate-slide-in-right`, which meant the panel slid in and then vanished
 * instantly — the closing frame is the one people actually notice. The panels now
 * animate both ways, with the same shell, so there is exactly one place to change.
 *
 * Presence is `useExitVisible`, not `AnimatePresence`: the AnimatePresence child
 * would be `Dialog.Content`/`Dialog.Portal`, which are not motion components, so
 * the exit would be reported as complete on the first frame.
 */
export function MotionPanel({
  open,
  onOpenChange,
  modal = false,
  overlayClassName,
  contentClassName,
  testId,
  motion = "right",
  drag = false,
  children,
}: Props) {
  const reduce = useReducedMotionPref();
  const spec = VARIANTS[motion];
  const duration = reduce ? 0 : motion === "bottom" ? DURATION.sheet : DURATION.slow;
  const exit = useExitVisible(open, duration * 1000);
  const enter = motion === "center" ? { opacity: 0, scale: 0.96 } : { opacity: 0, [spec.axis]: spec.from };
  const settle = motion === "center" ? { opacity: 1, scale: 1 } : { opacity: 1, [spec.axis]: 0 };
  const leave = motion === "center" ? { opacity: 0, scale: 0.98 } : { opacity: 0, [spec.axis]: spec.from };
  const swipeOffset = 96;
  const swipeSpeed = 500;

  return (
    <Dialog.Root modal={modal} open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal forceMount>
        {exit.shown ? (
          <>
            <Dialog.Overlay asChild forceMount>
              <m.div
                className={cn(
                  "fixed inset-0 z-40 bg-black/55 backdrop-blur-sm",
                  !open && "pointer-events-none",
                  overlayClassName,
                )}
                initial={{ opacity: 0 }}
                animate={open ? { opacity: 1 } : { opacity: 0 }}
                transition={{ duration: reduce ? 0 : DURATION.base, ease: EASE }}
              />
            </Dialog.Overlay>
            <Dialog.Content asChild forceMount>
              <m.div
                data-testid={testId}
                className={contentClassName}
                initial={reduce ? { opacity: 0 } : enter}
                animate={open ? (reduce ? { opacity: 1 } : settle) : reduce ? { opacity: 0 } : leave}
                transition={{ duration, ease: EASE }}
                drag={!reduce && drag ? spec.axis : false}
                dragConstraints={{ top: 0, bottom: 0, left: 0, right: 0 }}
                dragElastic={{ top: 0, bottom: 0.35, left: 0, right: 0.35 }}
                onDragEnd={(_event, info) => {
                  const moved = spec.axis === "y" ? info.offset.y : info.offset.x;
                  const speed = spec.axis === "y" ? info.velocity.y : info.velocity.x;
                  // 96 px or a flick: a small accidental drag snaps back instead
                  // of closing the panel.
                  if (moved > swipeOffset || speed > swipeSpeed) onOpenChange(false);
                }}
              >
                {children}
              </m.div>
            </Dialog.Content>
          </>
        ) : null}
      </Dialog.Portal>
    </Dialog.Root>
  );
}
