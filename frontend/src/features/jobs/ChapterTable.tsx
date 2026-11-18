import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, Headphones, Loader2, RotateCcw, Search } from "lucide-react";
import { formatBytes, getJobChapters, type Job } from "../../lib/api";
import { cn } from "../../lib/cn";
import { t } from "../../lib/i18n";

const PAGE = 200;

/**
 * One row per chapter of a job.
 *
 * The job page used to show only the *current* chunk plus a "chapter 232" line
 * in the progress block, so a chapter that failed, or one that never got an
 * audio render, could only be found by reading the log. This table answers
 * "which chapter is 232", "is it translated", "is its audio cached" and gives
 * each row the one action that makes sense: re-translate from here, or listen
 * to it.
 */
export function ChapterTable({ job }: { job: Job }) {
  const query = useQuery({
    queryKey: ["job-chapters", job.id],
    queryFn: () => getJobChapters(job.id),
    staleTime: 60_000,
  });
  const [filter, setFilter] = useState("");
  const [limit, setLimit] = useState(PAGE);

  const rows = query.data?.chapters || [];
  const lastCompleted = query.data?.last_completed || 0;

  const filtered = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    if (!needle) return rows;
    return rows.filter(
      (row) => String(row.n) === needle
        || String(row.n).startsWith(needle)
        || row.title.toLowerCase().includes(needle),
    );
  }, [rows, filter]);

  // Start the window at the chapter the job is on: that is what the user came
  // for, and rendering 900 rows of table costs more than it tells.
  const offset = useMemo(() => {
    if (filter.trim() || !lastCompleted) return 0;
    const index = filtered.findIndex((row) => row.n === lastCompleted + 1);
    return index > 40 ? index - 10 : 0;
  }, [filter, filtered, lastCompleted]);

  if (query.isLoading) {
    return <div className="flex items-center gap-3 p-6 text-sm text-muted"><Loader2 className="h-4 w-4 animate-spin text-accent" /> {t("Đang đọc mục lục…")}</div>;
  }
  if (query.isError) {
    return <p className="p-6 text-sm text-danger">{t("Không tải được danh sách chương.")}</p>;
  }

  const visible = filtered.slice(offset, offset + limit);
  const output = String(job.params.output || "");

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <label className="relative min-w-48 flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-faint" />
          <input
            className="input min-h-9 pl-9 text-xs"
            type="search"
            value={filter}
            onChange={(event) => { setFilter(event.target.value); setLimit(PAGE); }}
            placeholder={t("Lọc theo số hoặc tên chương…")}
          />
        </label>
        <span className="text-xs text-faint">
          {query.data?.total ? `${filtered.length}/${query.data.total}` : ""} {t("chương")}
          {lastCompleted ? ` · ${t("đã dịch tới {n}", { n: lastCompleted })}` : ""}
        </span>
      </div>

      {/* Below sm a 664px table inside a 314px viewport only scrolls sideways,
          which hides the column headers and the actions. Phones get cards. */}
      <ul className="divide-y divide-line overflow-hidden rounded-xl border border-line sm:hidden" data-testid="chapter-cards">
        {visible.map((row) => (
          <li key={row.n} className="flex items-start gap-2 p-3">
            <div className="min-w-0 flex-1">
              <p className="flex items-center gap-2 text-xs text-faint">
                <span className="tabular-nums">#{row.n}</span>
                <span className={cn(
                  "rounded-full border px-1.5 py-0.5 text-[11px] font-medium",
                  row.translated
                    ? "border-ok/25 bg-ok/12 text-ok"
                    : "border-line bg-surface-2 text-faint",
                )}>
                  {row.translated ? t("Đã dịch") : t("Chưa dịch")}
                </span>
                {row.audio_pieces ? (
                  <span className="inline-flex items-center gap-1 text-ok" title={`${row.audio_pieces} ${t("đoạn")} · ${formatBytes(row.audio_bytes)}`}>
                    <Headphones className="h-3 w-3" /> {formatBytes(row.audio_bytes)}
                  </span>
                ) : null}
              </p>
              <p className="mt-1 line-clamp-2 text-sm text-ink">{row.title || "—"}</p>
              <p className="mt-0.5 text-xs text-muted">{row.chars ? `${row.chars.toLocaleString()} ${t("ký tự")}` : ""}</p>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              {row.translated && output ? (
                <Link
                  className="btn btn-secondary min-h-10 px-2.5 text-xs"
                  to={`/read?path=${encodeURIComponent(output)}&n=${row.n}`}
                  aria-label={t("Đọc chương này")}
                  title={t("Đọc chương này")}
                >
                  <BookOpen className="h-4 w-4" />
                </Link>
              ) : null}
              {job.params.input ? (
                <Link
                  className="btn btn-ghost min-h-10 px-2.5 text-xs"
                  to={`/jobs/new?input=${encodeURIComponent(String(job.params.input))}&output=${encodeURIComponent(output)}&from=${row.n}`}
                  aria-label={t("Dịch lại từ chương này")}
                  title={t("Dịch lại từ chương này")}
                >
                  <RotateCcw className="h-4 w-4" />
                </Link>
              ) : null}
            </div>
          </li>
        ))}
      </ul>

      <div className="hidden overflow-x-auto rounded-xl border border-line sm:block">
        <table className="w-full min-w-[34rem] border-collapse text-xs">
          <thead className="bg-surface-2/60 text-left text-[11px] uppercase tracking-wide text-faint">
            <tr>
              <th className="px-3 py-2 font-medium">#</th>
              <th className="px-3 py-2 font-medium">{t("Chương")}</th>
              <th className="px-3 py-2 text-right font-medium">{t("Ký tự")}</th>
              <th className="px-3 py-2 font-medium">{t("Trạng thái")}</th>
              <th className="px-3 py-2 font-medium">Audio</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {visible.map((row) => (
              <tr key={row.n} className="border-t border-line/70 align-middle hover:bg-surface-2/40">
                <td className="px-3 py-1.5 tabular-nums text-faint">{row.n}</td>
                <td className="max-w-[22rem] truncate px-3 py-1.5 text-ink" title={row.title}>{row.title || "—"}</td>
                <td className="px-3 py-1.5 text-right tabular-nums text-muted">{row.chars ? row.chars.toLocaleString() : "—"}</td>
                <td className="px-3 py-1.5">
                  <span className={cn(
                    "rounded-full border px-1.5 py-0.5 text-[12px] font-medium",
                    row.translated
                      ? "border-ok/25 bg-ok/12 text-ok"
                      : "border-line bg-surface-2 text-faint",
                  )}>
                    {row.translated ? t("Đã dịch") : t("Chưa dịch")}
                  </span>
                </td>
                <td className="px-3 py-1.5">
                  {row.audio_pieces ? (
                    <span className="inline-flex items-center gap-1 text-[12px] text-accent" title={`${row.audio_pieces} ${t("đoạn")} · ${formatBytes(row.audio_bytes)}`}>
                      <Headphones className="h-3 w-3" /> {formatBytes(row.audio_bytes)}
                    </span>
                  ) : <span className="text-[12px] text-faint">—</span>}
                </td>
                <td className="px-3 py-1.5">
                  <div className="flex items-center justify-end gap-1">
                    {row.translated && output ? (
                      <Link
                        className="btn btn-ghost min-h-7 px-2 text-[12px]"
                        to={`/read?path=${encodeURIComponent(output)}&n=${row.n}`}
                        title={t("Đọc chương này")}
                      >
                        <BookOpen className="h-3 w-3" />
                      </Link>
                    ) : null}
                    {job.params.input ? (
                      <Link
                        className="btn btn-ghost min-h-7 px-2 text-[12px]"
                        to={`/jobs/new?input=${encodeURIComponent(String(job.params.input))}&output=${encodeURIComponent(output)}&from=${row.n}`}
                        title={t("Dịch lại từ chương này")}
                      >
                        <RotateCcw className="h-3 w-3" />
                      </Link>
                    ) : null}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {offset + limit < filtered.length ? (
        <button className="btn btn-secondary min-h-9 text-xs" onClick={() => setLimit((value) => value + PAGE)}>
          {t("Xem thêm {n} chương", { n: Math.min(PAGE, filtered.length - offset - limit) })}
        </button>
      ) : null}
    </div>
  );
}
