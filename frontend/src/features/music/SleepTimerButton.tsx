import { useEffect, useRef, useState } from "react";
import { Timer, X } from "lucide-react";
import { SLEEP_OPTIONS, sleepLabel, sleepRemaining } from "./playlists.mjs";
import { cn } from "../../lib/cn";
import { t } from "../../lib/i18n";

type Props = {
  minutes: number | null;
  onChange: (minutes: number | null) => void;
  className?: string;
  compact?: boolean;
};

/**
 * Sleep-timer picker.  The old button cycled 15 → 30 → 60 on every click and
 * looked identical in all three modes, so there was no way to tell which one
 * was armed; the label now shows the chosen duration and a menu lists them.
 */
export function SleepTimerButton({ minutes, onChange, className, compact }: Props) {
  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(Date.now());
  // The countdown in the tooltip: started whenever a duration is armed.
  const [deadline, setDeadline] = useState<number | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (event: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  useEffect(() => {
    setDeadline(minutes ? Date.now() + minutes * 60_000 : null);
    setNow(Date.now());
    if (!minutes) return;
    const timer = window.setInterval(() => setNow(Date.now()), 15_000);
    return () => window.clearInterval(timer);
  }, [minutes]);

  const label = sleepLabel(minutes);
  const remaining = minutes && deadline ? sleepRemaining(deadline, now) : "";

  return (
    <div className={cn("relative", className)} ref={boxRef}>
      <button
        type="button"
        className={cn(
          "focus-ring flex items-center gap-1 rounded-lg p-2 text-faint hover:text-ink",
          minutes && "bg-accent-soft text-accent",
        )}
        onClick={() => setOpen((value) => !value)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={minutes ? `Hẹn giờ ngủ ${minutes} phút` : t("Hẹn giờ ngủ")}
        title={minutes ? `Hẹn giờ ngủ: còn ${remaining} (${minutes} phút)` : t("Hẹn giờ ngủ")}
      >
        <Timer className="h-4 w-4" />
        {label && !compact ? <span className="text-[11px] font-semibold tabular-nums">{label}</span> : null}
      </button>
      {open ? (
        <div
          role="menu"
          className="absolute bottom-full right-0 z-50 mb-2 w-44 overflow-hidden rounded-xl border border-line bg-surface p-1 shadow-2xl"
        >
          <p className="px-2 py-1 text-[10px] uppercase tracking-wide text-faint">{t("Hẹn giờ tắt nhạc")}</p>
          {SLEEP_OPTIONS.map((value) => (
            <button
              key={value}
              type="button"
              role="menuitemradio"
              aria-checked={minutes === value}
              className={cn(
                "flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-left text-xs",
                minutes === value ? "bg-accent-soft text-accent" : "text-muted hover:bg-surface-2 hover:text-ink",
              )}
              onClick={() => { onChange(value); setOpen(false); }}
            >
              <span>{value} phút</span>
              {minutes === value ? <span className="text-[10px]">{remaining}</span> : null}
            </button>
          ))}
          <button
            type="button"
            role="menuitemradio"
            aria-checked={!minutes}
            className={cn(
              "mt-1 flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-xs",
              !minutes ? "bg-surface-2 text-ink" : "text-muted hover:bg-surface-2 hover:text-ink",
            )}
            onClick={() => { onChange(null); setOpen(false); }}
          >
            <X className="h-3 w-3" /> Tắt hẹn giờ
          </button>
        </div>
      ) : null}
    </div>
  );
}
