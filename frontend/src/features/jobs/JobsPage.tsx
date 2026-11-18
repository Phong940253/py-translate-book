import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, Loader2, PlusCircle, RefreshCw, Search } from "lucide-react";
import type { JobStatus } from "../../lib/api";
import { getJobs } from "../../lib/api";
import { cn } from "../../lib/cn";
import { t } from "../../lib/i18n";
import { bookName, jobPercentOf, jobStatusBadge, jobStatusLabel } from "./jobStatus";

const FILTERS: Array<{ id: "all" | JobStatus; label: string }> = [
  { id: "all", label: "Tất cả" },
  { id: "running", label: "Đang dịch" },
  { id: "queued", label: "Đang chờ" },
  { id: "interrupted", label: "Gián đoạn" },
  { id: "done", label: "Hoàn tất" },
  { id: "error", label: "Lỗi" },
  { id: "stopped", label: "Đã dừng" },
];

function formatDate(timestamp: number | undefined): string {
  if (!timestamp) return "";
  return new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short" }).format(new Date(timestamp * 1000));
}

/**
 * The job list as its own page.
 *
 * `/jobs` used to render the 404 page while the only job list was six rows on
 * the dashboard, so "open the jobs page" was not an available move. Filter and
 * query live in the URL for the same reason the library does it: the state
 * survives a reload and the back button.
 */
export function JobsPage() {
  const [params, setParams] = useSearchParams();
  const status = (params.get("status") || "all") as "all" | JobStatus;
  const query = params.get("q") || "";
  const jobsQuery = useQuery({ queryKey: ["jobs"], queryFn: getJobs, refetchInterval: 5000 });
  const [needle, setNeedle] = useState(query);

  const jobs = jobsQuery.data?.jobs ?? [];

  const counts = useMemo(() => {
    const map: Record<string, number> = { all: jobs.length };
    for (const job of jobs) map[job.status] = (map[job.status] || 0) + 1;
    return map;
  }, [jobs]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return jobs
      .filter((job) => status === "all" || job.status === status)
      .filter((job) => !q
        || bookName(job).toLowerCase().includes(q)
        || String(job.params.description || "").toLowerCase().includes(q)
        || job.id.includes(q))
      .sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
  }, [jobs, status, query]);

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-faint">{t("Hàng đợi")}</p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-ink sm:text-3xl">{t("Tất cả job")}</h1>
          <p className="mt-1 text-sm text-muted">
            {t("{n} job · {running} đang chạy", { n: jobs.length, running: counts.running || 0 })}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="btn btn-ghost min-h-10"
            onClick={() => void jobsQuery.refetch()}
            aria-label={t("Làm mới")}
          >
            <RefreshCw className={cn("h-4 w-4", jobsQuery.isFetching && "animate-spin")} />
          </button>
          <Link to="/jobs/new" className="btn btn-primary min-h-10">
            <PlusCircle className="h-4 w-4" /> {t("Dịch sách mới")}
          </Link>
        </div>
      </header>

      <div className="flex flex-wrap items-center gap-2">
        {FILTERS.map((item) => (
          <button
            key={item.id}
            type="button"
            aria-pressed={status === item.id}
            onClick={() => setParam("status", item.id === "all" ? "" : item.id)}
            className={cn(
              "focus-ring inline-flex min-h-9 items-center gap-1.5 rounded-full border px-3 text-xs font-medium",
              status === item.id
                ? "border-accent/40 bg-accent-soft text-accent"
                : "border-line text-muted hover:bg-surface-2 hover:text-ink",
            )}
          >
            {t(item.label)}
            <span className="tabular-nums text-faint">{counts[item.id] || 0}</span>
          </button>
        ))}
        <form
          className="relative ml-auto min-w-48 flex-1 sm:max-w-xs"
          onSubmit={(event) => { event.preventDefault(); setParam("q", needle.trim()); }}
        >
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-faint" />
          <input
            className="input min-h-9 pl-9 text-xs"
            type="search"
            value={needle}
            onChange={(event) => { setNeedle(event.target.value); setParam("q", event.target.value.trim()); }}
            placeholder={t("Tìm theo tên sách hoặc id…")}
            aria-label={t("Tìm job")}
          />
        </form>
      </div>

      {jobsQuery.isLoading ? (
        <div className="card flex items-center gap-3 p-6 text-sm text-muted">
          <Loader2 className="h-4 w-4 animate-spin text-accent" /> {t("Đang tải job…")}
        </div>
      ) : visible.length === 0 ? (
        <div className="card flex flex-col items-start gap-3 p-6">
          <p className="text-sm text-muted">
            {jobs.length ? t("Không có job nào khớp bộ lọc.") : t("Chưa có job nào.")}
          </p>
          <Link to="/jobs/new" className="btn btn-secondary min-h-10">
            <PlusCircle className="h-4 w-4" /> {t("Tạo job đầu tiên")}
          </Link>
        </div>
      ) : (
        <ul className="card divide-y divide-line overflow-hidden" data-testid="jobs-list">
          {visible.map((job) => {
            const pct = jobPercentOf(job);
            const chapters = Number(job.progress?.total_chapters || 0);
            const done = Number(job.progress?.last_completed || 0);
            const readHref = job.params.output && job.output_exists
              ? `/read?path=${encodeURIComponent(String(job.params.output))}&n=${Math.max(1, done)}`
              : "";
            return (
              <li key={job.id} className="flex min-w-0 items-center gap-2 pr-3 sm:pr-4">
                <Link
                  to={`/jobs/${job.id}`}
                  data-testid="job-row"
                  className="flex min-w-0 flex-1 items-center gap-3 py-3 pl-4 transition hover:bg-surface-2/60 sm:pl-5"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-sm font-semibold text-ink">{bookName(job) || job.id}</span>
                      <span className={cn("rounded-full border px-2 py-0.5 text-[12px] font-medium", jobStatusBadge(job.status))}>
                        {jobStatusLabel(job.status)}
                      </span>
                      {job.params.description ? (
                        <span className="truncate text-xs text-muted">{String(job.params.description)}</span>
                      ) : null}
                    </div>
                    <div className="mt-1.5 flex items-center gap-2">
                      <div className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-surface-2">
                        <div
                          className={cn("h-full rounded-full", job.status === "error" ? "bg-danger" : "bg-accent")}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      <span className="shrink-0 text-xs tabular-nums text-muted">
                        {chapters ? `${done}/${chapters}` : `${pct}%`}
                      </span>
                    </div>
                    <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-faint">
                      <span className="font-mono">{job.id}</span>
                      {job.created_at ? <span>· {formatDate(job.created_at)}</span> : null}
                      {job.error ? <span className="text-danger">· {job.error}</span> : null}
                    </p>
                  </div>
                </Link>
                {readHref ? (
                  <Link
                    to={readHref}
                    className="btn btn-ghost hidden min-h-9 sm:flex"
                    title={t("Đọc bản dịch")}
                    aria-label={t("Đọc bản dịch")}
                  >
                    <BookOpen className="h-4 w-4" />
                  </Link>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
