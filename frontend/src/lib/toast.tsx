import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { CheckCircle2, Info, X, XCircle } from "lucide-react";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { cn } from "./cn";
import { useReducedMotionPref } from "./motion";
import { DURATION, EASE, DISTANCE } from "./motionTokens";

export type ToastKind = "success" | "error" | "info";

type ToastAction = {
  label: string;
  onClick: () => void;
};

type ToastItem = {
  id: number;
  kind: ToastKind;
  message: string;
  action?: ToastAction;
};

type ToastApi = {
  show: (kind: ToastKind, message: string, action?: ToastAction) => void;
  success: (message: string, action?: ToastAction) => void;
  error: (message: string) => void;
  info: (message: string) => void;
};

const UNDO_TTL = 7000;

const ToastContext = createContext<ToastApi | null>(null);

const TTL: Record<ToastKind, number> = { success: 4000, info: 5000, error: 9000 };

/**
 * App-wide transient messages.
 *
 * Every mutation used to report its result differently: a paragraph under the
 * form, a `setMessage` next to a button, sometimes nothing at all. A failed
 * save could therefore scroll out of view and look like a success. One toast
 * stack fixes that: the message is on screen wherever the user is, it never
 * displaces the layout, and errors stay longer than successes.
 */
export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const reduce = useReducedMotionPref();
  const nextId = useRef(1);

  const dismiss = useCallback((id: number) => {
    setItems((current) => current.filter((item) => item.id !== id));
  }, []);

  const show = useCallback((kind: ToastKind, message: string, action?: ToastAction) => {
    const text = String(message || "").trim();
    if (!text) return;
    const id = nextId.current;
    nextId.current += 1;
    setItems((current) => [...current.slice(-4), { id, kind, message: text, action }]);
    window.setTimeout(() => dismiss(id), action ? UNDO_TTL : TTL[kind]);
  }, [dismiss]);

  const api = useMemo<ToastApi>(() => ({
    show,
    success: (message: string, action?: ToastAction) => show("success", message, action),
    error: (message: string) => show("error", message),
    info: (message: string) => show("info", message),
  }), [show]);

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div
        // One live region for the whole app: screen readers announce additions
        // without the page needing focus.
        aria-live="polite"
        aria-atomic="false"
        className="pointer-events-none fixed inset-x-0 bottom-4 z-[60] flex flex-col items-center gap-2 px-4 sm:bottom-6 sm:left-auto sm:right-6 sm:items-end sm:px-0"
      >
        <AnimatePresence initial={false}>
        {items.map((item) => (
          <m.div
            key={item.id}
            layout={!reduce}
            data-testid="toast"
            data-kind={item.kind}
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: DISTANCE.nudge, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={reduce ? { opacity: 0 } : { opacity: 0, scale: 0.96 }}
            transition={{ duration: reduce ? 0 : DURATION.base, ease: EASE }}
            className={cn(
              "pointer-events-auto flex w-full max-w-md items-start gap-2.5 rounded-xl border px-3.5 py-2.5 text-sm shadow-xl backdrop-blur",
              item.kind === "success" && "border-ok/40 bg-ok/12 text-ok",
              item.kind === "error" && "border-danger/50 bg-danger/12 text-danger",
              item.kind === "info" && "border-line bg-surface/95 text-ink",
            )}
          >
            {item.kind === "success" ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              : item.kind === "error" ? <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
                : <Info className="mt-0.5 h-4 w-4 shrink-0" />}
            <p className="min-w-0 flex-1 break-words leading-snug">{item.message}</p>
            {item.action ? (
              <button
                type="button"
                onClick={() => { item.action!.onClick(); dismiss(item.id); }}
                className="shrink-0 rounded-md border border-current/30 px-2 py-0.5 text-xs font-semibold uppercase tracking-wide transition hover:bg-current/10"
              >
                {item.action.label}
              </button>
            ) : null}
            <button
              type="button"
              onClick={() => dismiss(item.id)}
              className="shrink-0 rounded p-0.5 opacity-70 transition hover:opacity-100"
              aria-label={item.kind === "error" ? "Dismiss error" : "Dismiss message"}
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </m.div>
        ))}
        </AnimatePresence>
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastApi {
  const context = useContext(ToastContext);
  if (!context) throw new Error("useToast must be used inside <ToastProvider>");
  return context;
}

/** Turn an unknown thrown value into a sentence for a toast. */
export function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) return `${fallback} ${error.message}`;
  if (typeof error === "string" && error) return `${fallback} ${error}`;
  return fallback;
}

/** Toast once per mount for a query error, so a broken endpoint is not silent. */
export function useQueryErrorToast(error: unknown, fallback: string) {
  const toast = useToast();
  const seen = useRef<unknown>(null);
  useEffect(() => {
    if (!error || seen.current === error) return;
    seen.current = error;
    toast.error(errorMessage(error, fallback));
  }, [error, fallback, toast]);
}
