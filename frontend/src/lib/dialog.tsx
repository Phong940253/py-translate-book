import { useEffect, useId, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import * as Dialog from "@radix-ui/react-dialog";
import * as m from "motion/react-m";
import { t } from "./i18n";
import { cn } from "./cn";
import { MotionProvider, useExitVisible, useReducedMotionPref } from "./motion";
import { DURATION, EASE, DISTANCE } from "./motionTokens";

type ConfirmOptions = {
  title: string;
  description?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
};

type PromptOptions = {
  title: string;
  label?: string;
  defaultValue?: string;
  placeholder?: string;
  confirmLabel?: string;
  multiline?: boolean;
};

/**
 * Mount a promise-based dialog and hand the body two callbacks.
 *
 * `done` resolves the promise as soon as the user chooses — the caller must not
 * wait for pixels. `onClosed` unmounts the React root, and is only called once
 * the exit animation has actually finished, so the last frame users see is the
 * animation and not a hard cut.
 */
function shell(
  render: (done: (value: unknown) => void, onClosed: () => void) => React.ReactNode,
) {
  return new Promise<unknown>((resolve) => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    let answered = false;
    const done = (value: unknown) => {
      if (answered) return;
      answered = true;
      resolve(value);
    };
    const onClosed = () => {
      // Called from inside this root's own effect; React refuses to unmount a
      // root while it is still rendering it.
      queueMicrotask(() => {
        root.unmount();
        host.remove();
      });
    };
    // A confirm/prompt gets its own React root, so it is *outside* the app's
    // `MotionProvider`. Without its own provider `m` has no feature set loaded and
    // silently renders the `initial` style only — the dialog appeared frozen at
    // opacity 0. The provider re-uses the same lazily imported chunk the rest of
    // the app already has cached.
    root.render(<MotionProvider>{render(done, onClosed)}</MotionProvider>);
  });
}

/** Shared motion for both dialogs: overlay fades, panel scales in from .96. */
function useDialogMotion() {
  const reduce = useReducedMotionPref();
  const duration = reduce ? 0 : DURATION.base;
  return {
    reduce,
    // The exit lives exactly as long as the panel animation, so the presence hook
    // and `transition.duration` cannot drift apart.
    panelSeconds: duration,
    overlay: {
      initial: { opacity: 0 },
      animate: { opacity: 1 },
      exit: { opacity: 0 },
      transition: { duration },
    },
    panel: {
      initial: reduce ? { opacity: 0 } : { opacity: 0, scale: 0.96, y: DISTANCE.nudge },
      animate: { opacity: 1, scale: 1, y: 0 },
      exit: reduce ? { opacity: 0 } : { opacity: 0, scale: 0.98 },
      transition: { duration, ease: EASE },
    },
  };
}

function ConfirmBody({
  options,
  done,
  onClosed,
}: {
  options: ConfirmOptions;
  done: (value: boolean) => void;
  onClosed: () => void;
}) {
  // The dialog mounts already open; answering flips `open`, which turns the
  // entrance into the exit. `useExitVisible` keeps the DOM alive until motion
  // reports the animation complete — no timer guesses.
  const [open, setOpen] = useState(true);
  const answered = useRef(false);
  const motion = useDialogMotion();
  const exit = useExitVisible(open, motion.panelSeconds * 1000);
  useEffect(() => { if (!exit.shown) onClosed(); }, [exit.shown, onClosed]);
  const close = (value: boolean) => {
    if (answered.current) return;
    answered.current = true;
    done(value);
    setOpen(false);
  };
  return (
    <Dialog.Root open={open} onOpenChange={(next) => { if (!next) close(false); }}>
      <Dialog.Portal forceMount>
        {exit.shown ? (
          <>
            <Dialog.Overlay asChild forceMount>
              <m.div
                // While leaving, the overlay must not eat a click aimed at the
                // page behind it.
                className={cn("fixed inset-0 z-[60] bg-black/65 backdrop-blur-sm", !open && "pointer-events-none")}
                initial={motion.overlay.initial}
                animate={open ? motion.overlay.animate : motion.overlay.exit}
                transition={motion.overlay.transition}
              />
            </Dialog.Overlay>
            <Dialog.Content asChild forceMount>
              <m.div
                data-testid="confirm-dialog"
                className="fixed left-1/2 top-1/2 z-[61] w-[calc(100vw-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-line bg-surface p-5 shadow-dialog outline-none"
                initial={motion.panel.initial}
                animate={open ? motion.panel.animate : motion.panel.exit}
                transition={motion.panel.transition}
              >
                <Dialog.Title className="text-base font-semibold text-ink">{options.title}</Dialog.Title>
                {options.description ? (
                  <Dialog.Description className="mt-2 text-sm leading-6 text-muted">{options.description}</Dialog.Description>
                ) : null}
                <div className="mt-5 flex justify-end gap-2">
                  <button type="button" className="btn btn-secondary min-h-10 px-4 text-sm" onClick={() => close(false)}>
                    {options.cancelLabel ?? t("Huỷ")}
                  </button>
                  <button
                    type="button"
                    autoFocus
                    className={cn("btn min-h-10 px-4 text-sm", options.danger ? "btn-danger" : "btn-primary")}
                    onClick={() => close(true)}
                  >
                    {options.confirmLabel ?? t("Đồng ý")}
                  </button>
                </div>
              </m.div>
            </Dialog.Content>
          </>
        ) : null}
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function PromptBody({
  options,
  done,
  onClosed,
}: {
  options: PromptOptions;
  done: (value: string | null) => void;
  onClosed: () => void;
}) {
  const [value, setValue] = useState(options.defaultValue ?? "");
  const [open, setOpen] = useState(true);
  const answered = useRef(false);
  const inputId = useId();
  const motion = useDialogMotion();
  const exit = useExitVisible(open, motion.panelSeconds * 1000);
  useEffect(() => { if (!exit.shown) onClosed(); }, [exit.shown, onClosed]);
  const close = (result: string | null) => {
    if (answered.current) return;
    answered.current = true;
    done(result);
    setOpen(false);
  };
  const submit = () => {
    const text = value.trim();
    if (!text) return;
    close(text);
  };
  return (
    <Dialog.Root open={open} onOpenChange={(next) => { if (!next) close(null); }}>
      <Dialog.Portal forceMount>
        {exit.shown ? (
          <>
            <Dialog.Overlay asChild forceMount>
              <m.div
                className={cn("fixed inset-0 z-[60] bg-black/65 backdrop-blur-sm", !open && "pointer-events-none")}
                initial={motion.overlay.initial}
                animate={open ? motion.overlay.animate : motion.overlay.exit}
                transition={motion.overlay.transition}
              />
            </Dialog.Overlay>
            <Dialog.Content asChild forceMount>
              <m.div
                data-testid="prompt-dialog"
                className="fixed left-1/2 top-1/2 z-[61] w-[calc(100vw-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-line bg-surface p-5 shadow-dialog outline-none"
                initial={motion.panel.initial}
                animate={open ? motion.panel.animate : motion.panel.exit}
                transition={motion.panel.transition}
              >
                <Dialog.Title className="text-base font-semibold text-ink">{options.title}</Dialog.Title>
                <form className="mt-3" onSubmit={(event) => { event.preventDefault(); submit(); }}>
                  {options.label ? (
                    <label htmlFor={inputId} className="mb-1 block text-xs font-medium text-muted">{options.label}</label>
                  ) : null}
                  {options.multiline ? (
                    <textarea
                      id={inputId}
                      className="input min-h-24 py-2 text-sm"
                      value={value}
                      placeholder={options.placeholder}
                      onChange={(event) => setValue(event.target.value)}
                      autoFocus
                    />
                  ) : (
                    <input
                      id={inputId}
                      className="input min-h-10 text-sm"
                      value={value}
                      placeholder={options.placeholder}
                      onChange={(event) => setValue(event.target.value)}
                      autoFocus
                    />
                  )}
                  <div className="mt-4 flex justify-end gap-2">
                    <button type="button" className="btn btn-secondary min-h-10 px-4 text-sm" onClick={() => close(null)}>
                      {t("Huỷ")}
                    </button>
                    <button type="submit" className="btn btn-primary min-h-10 px-4 text-sm" disabled={!value.trim()}>
                      {options.confirmLabel ?? t("Lưu")}
                    </button>
                  </div>
                </form>
              </m.div>
            </Dialog.Content>
          </>
        ) : null}
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/**
 * Promise-based confirm/prompt on top of the design system.
 *
 * The app used window.confirm/alert/prompt in 18 places: they block the whole
 * tab, ignore the theme, cannot be translated by the app's own dictionary and
 * look nothing like the rest of the UI. These helpers keep the call sites just
 * as short (`if (!(await confirmAction(...))) return;`) while rendering a real
 * dialog.
 *
 * The promise resolves on the click, not when the animation ends, so the caller
 * (a mutation, a delete) never waits on pixels.
 */
export function confirmAction(options: ConfirmOptions): Promise<boolean> {
  return shell((done, onClosed) => (
    <ConfirmBody
      options={options}
      done={done as (value: boolean) => void}
      onClosed={onClosed}
    />
  )) as Promise<boolean>;
}

export function promptText(options: PromptOptions): Promise<string | null> {
  return shell((done, onClosed) => (
    <PromptBody
      options={options}
      done={done as (value: string | null) => void}
      onClosed={onClosed}
    />
  )) as Promise<string | null>;
}
