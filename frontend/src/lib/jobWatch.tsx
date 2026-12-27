import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getJobs, type Job } from "./api";
import { bookName, isRunning, jobPercentOf, NOTIFY_STATUSES } from "../features/jobs/jobStatus";
import { t } from "./i18n";

type JobWatchApi = {
  jobs: Job[];
  running: Job[];
  active: Job | null;
  percent: number;
  notificationsSupported: boolean;
  notificationsEnabled: boolean;
  enableNotifications: () => Promise<boolean>;
};

const JobWatchContext = createContext<JobWatchApi | null>(null);

const POLL_MS = 5000;

function titleBase(): string {
  const current = document.title || "";
  // Strip a progress prefix left behind by a previous render of this provider.
  const marker = current.indexOf(" · ");
  return marker >= 0 && /%/.test(current.slice(0, marker)) ? current.slice(marker + 3) : current;
}

/**
 * Watch every job from anywhere in the app.
 *
 * Two things needed the same data: the header pill ("a job is running, 42 %")
 * and the background notifications. Both read the shared `["jobs"]` query the
 * dashboard already polls, so this costs no extra requests.
 *
 * `document.title` carries the percentage too: a background tab shows "37 % ·
 * <book>" instead of the static app name, which is the cheapest possible
 * progress indicator and needs no permission.
 */
export function JobWatchProvider({ children }: { children: React.ReactNode }) {
  const query = useQuery({ queryKey: ["jobs"], queryFn: getJobs, refetchInterval: POLL_MS });
  const jobs = query.data?.jobs ?? [];

  const running = useMemo(() => jobs.filter(isRunning), [jobs]);
  const active = running[0] ?? null;
  const percent = jobPercentOf(active);

  const baseTitle = useRef<string>("");
  useEffect(() => {
    baseTitle.current = titleBase();
  }, []);

  useEffect(() => {
    const base = baseTitle.current || document.title;
    if (active) {
      document.title = `${percent}% · ${bookName(active)} — ${base}`;
      return;
    }
    if (base) document.title = base;
  }, [active, percent]);

  const [notificationsEnabled, setNotificationsEnabled] = useState(
    () => typeof Notification !== "undefined" && Notification.permission === "granted",
  );
  const notificationsSupported = typeof Notification !== "undefined";

  const enableNotifications = useCallback(async () => {
    if (typeof Notification === "undefined") return false;
    if (Notification.permission === "granted") {
      setNotificationsEnabled(true);
      return true;
    }
    if (Notification.permission === "denied") return false;
    const result = await Notification.requestPermission();
    setNotificationsEnabled(result === "granted");
    return result === "granted";
  }, []);

  // Remember which jobs were already finished when the page loaded, so opening
  // the app does not replay notifications for last week's runs.
  const known = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (known.current || !query.isSuccess) return;
    known.current = new Set(
      jobs.filter((job) => NOTIFY_STATUSES.includes(job.status)).map((job) => job.id),
    );
  }, [jobs, query.isSuccess]);

  useEffect(() => {
    if (!known.current) return;
    for (const job of jobs) {
      // Resumed: its next ending is news again.
      if (isRunning(job)) known.current.delete(job.id);
    }
    if (!notificationsEnabled) return;
    for (const job of jobs) {
      if (!NOTIFY_STATUSES.includes(job.status) || known.current.has(job.id)) continue;
      known.current.add(job.id);
      const book = bookName(job);
      const body = job.status === "done"
        ? t("Dịch xong {book}", { book })
        : job.status === "interrupted"
          ? t("Job bị gián đoạn: {book}", { book })
          : t("Job lỗi: {book}", { book });
      try {
        const note = new Notification(t("Translate Book Manager"), { body, tag: job.id });
        note.onclick = () => {
          // A click should land on the job, even from another tab.
          window.focus();
          window.location.href = `/jobs/${job.id}`;
          note.close();
        };
      } catch {
        // A notification that cannot be shown must never break the page.
      }
    }
  }, [jobs, notificationsEnabled]);

  const api = useMemo<JobWatchApi>(() => ({
    jobs,
    running,
    active,
    percent,
    notificationsSupported,
    notificationsEnabled,
    enableNotifications,
  }), [jobs, running, active, percent, notificationsSupported, notificationsEnabled, enableNotifications]);

  return <JobWatchContext.Provider value={api}>{children}</JobWatchContext.Provider>;
}

export function useJobWatch(): JobWatchApi {
  const context = useContext(JobWatchContext);
  if (!context) throw new Error("useJobWatch must be used inside <JobWatchProvider>");
  return context;
}
