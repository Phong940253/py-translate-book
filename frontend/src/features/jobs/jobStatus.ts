import type { Job, JobProgress, JobStatus } from "../../lib/api";

/** Clamp anything the API might send (undefined, null, NaN) into 0…100. */
function asNumber(value: unknown): number {
  const number = typeof value === "number" ? value : Number(value);
  return Number.isFinite(number) ? number : 0;
}

/**
 * Chapter-level progress for a translation job.
 *
 * `progress.last_completed / progress.total_chapters` is the only pair that
 * moves monotonically for every engine (chunk counters reset between
 * chapters), so it is what the job page, the title bar and the header pill all
 * show.
 */
export function jobPercent(progress: JobProgress | null | undefined): number {
  if (!progress) return 0;
  const total = asNumber(progress.total_chapters);
  if (total <= 0) return 0;
  const done = asNumber(progress.last_completed);
  return Math.max(0, Math.min(100, Math.round((done / total) * 100)));
}

export function jobPercentOf(job: Job | null | undefined): number {
  return jobPercent(job?.progress);
}

export const RUNNING_STATUSES: JobStatus[] = ["queued", "running"];

export function isRunning(job: Job | null | undefined): boolean {
  return Boolean(job && RUNNING_STATUSES.includes(job.status));
}

/** Terminal statuses worth a desktop notification. */
export const NOTIFY_STATUSES: JobStatus[] = ["done", "error", "interrupted"];

export function bookName(job: Job | null | undefined): string {
  const params = job?.params || {};
  const output = String(params.output || params.input || "");
  const base = output.split(/[\\/]/).pop() || "job";
  return base.replace(/\.epub$/i, "");
}
