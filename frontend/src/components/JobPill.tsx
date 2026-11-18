import { Link } from "react-router-dom";
import { BellRing, Loader2 } from "lucide-react";
import { cn } from "../lib/cn";
import { useJobWatch } from "../lib/jobWatch";
import { bookName } from "../features/jobs/jobStatus";
import { t } from "../lib/i18n";

/**
 * Header chip for a running job.
 *
 * The dashboard knew a job was running, and the job page knew its percentage,
 * but from any other page the app looked idle — which is how people start a
 * second translation of the same book. The pill mirrors `OfflinePill`: fixed,
 * small, and a link straight to the job.
 */
export function JobPill() {
  const { active, percent, notificationsSupported, notificationsEnabled, enableNotifications } = useJobWatch();

  if (!active) return null;

  return (
    <div
      role="status"
      data-testid="job-pill"
      className={cn(
        "fixed right-3 top-4 z-40 flex max-w-[calc(100vw-1.5rem)] items-center gap-2 rounded-full border border-accent/40 bg-accent-soft px-3 py-1.5 text-xs font-medium text-accent shadow-lg backdrop-blur",
      )}
    >
      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
      <Link to={`/jobs/${active.id}`} className="min-w-0 truncate hover:underline" title={t("Mở job đang chạy")}>
        {bookName(active)} · {percent}%
      </Link>
      {notificationsSupported && !notificationsEnabled ? (
        <button
          type="button"
          onClick={() => void enableNotifications()}
          className="shrink-0 rounded p-0.5 opacity-70 transition hover:opacity-100"
          title={t("Báo khi job xong")}
          aria-label={t("Bật thông báo khi job xong")}
        >
          <BellRing className="h-3.5 w-3.5" />
        </button>
      ) : null}
    </div>
  );
}
