import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, Headphones, Loader2, RotateCcw, ScrollText, Search } from "lucide-react";
import { formatBytes, getJobChapterLog, getJobChapters, type Job } from "../../lib/api";
import { cn } from "../../lib/cn";
import { t } from "../../lib/i18n";

const PAGE = 200;

/**
 * The log of one chapter, fetched only when its row is opened.
 *
 * Two files live per chapter: the warning log (what went wrong) and the model
 * I/O log (what was asked, what came back). Reading them side by side is how a
 * bad chapter gets attributed to the model instead of guesswork, so the panel
 * switches between them instead of merging megabytes of prompt into the
 * warnings.
 */
function ChapterLogPanel({ jobId, n }: { jobId: string; n: number }) {
  const [part, setPart] = useState<"log" | "io">("log");
  const io = part === "io";
  const query = useQuery({
    queryKey: ["job-chapter-log", jobId, n, part],
    queryFn: () => getJobChapterLog(jobId, n, part),
    staleTime: 60_000,
  });
  const tabs = (
    <div className="flex gap-1" role="tablist">
      {([
        ["log", t("Cảnh báo")],
        ["io", t("Model I/O")],
      ] as const).map(([value, label]) => (
        <button
          key={value}
          type="button"
          role="tab"
          aria-selected={part === value}
          data-testid={`chapter-log-tab-${value}`}
          className={cn(
            "btn min-h-8 px-2.5 text-xs",
            part === value ? "btn-secondary border-accent text-accent" : "btn-ghost",
          )}
          onClick={() => setPart(value)}
        >
          {label}
        </button>
      ))}
    </div>
  );
  if (query.isLoading) {
    return (
      <div className="space-y-2">
        {tabs}
        <p className="flex items-center gap-2 text-xs text-muted"><Loader2 className="h-3 w-3 animate-spin text-accent" /> {t("Đang đọc log…")}</p>
      </div>
    );
  }
  if (query.isError) {
    return (
      <div className="space-y-2">
        {tabs}
        <p className="text-xs text-danger">{t("Không tải được log của chương này.")}</p>
      </div>
    );
  }
  if (!query.data?.present) {
    return (
      <div className="space-y-2">
        {tabs}
        <p className="text-xs text-muted">
          {io
            ? t("Chương này không có file model I/O: chỉ job dịch sau khi bật tính năng này mới ghi lại prompt và câu trả lời của model.")
            : t("Chương này không có log riêng: chỉ những dòng cảnh báo được ghi lại, và job cũ hơn tính năng log-theo-chương thì không có file nào.")}
        </p>
      </div>
    );
  }
  return (
    <div className="space-y-1">
      {tabs}
      <p className="text-xs text-faint">
        {t("{n} dòng · {kb} KB", { n: query.data.lines, kb: Math.max(1, Math.round(query.data.chars / 1024)) })}
      </p>
      <pre
        data-testid={io ? "chapter-io-text" : "chapter-log-text"}
        className="max-h-80 overflow-auto rounded-lg border border-line bg-surface-2/60 p-2 text-xs leading-relaxed text-ink"
      >
        {query.data.text}
      </pre>
    </div>
  );
}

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
  // The job page follows the run live; this list has to follow with it, or the
  // chapters finished since it was opened keep saying "not translated".
  const { refetch } = query;
  const runKey = `${job.status}|${job.progress?.last_completed ?? ""}`;
  const seenRun = useRef(runKey);
  useEffect(() => {
    if (seenRun.current === runKey) return;
    seenRun.current = runKey;
    void refetch();
  }, [refetch, runKey]);
  const [showEarlier, setShowEarlier] = useState(false);
  const [filter, setFilter] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const [logFor, setLogFor] = useState<number | null>(null);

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
    if (showEarlier || filter.trim() || !lastCompleted) return 0;
    const index = filtered.findIndex((row) => row.n === lastCompleted + 1);
    return index > 40 ? index - 10 : 0;
  }, [filter, filtered, lastCompleted, showEarlier]);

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

      {offset > 0 ? (
        <button
          type="button"
          className="btn btn-ghost min-h-9 w-full text-xs"
          onClick={() => { setShowEarlier(true); setLimit((value) => value + offset); }}
        >
          {t("Hiện {n} chương trước", { n: offset })}
        </button>
      ) : null}

      {/* Below sm a 664px table inside a 314px viewport only scrolls sideways,
          which hides the column headers and the actions. Phones get cards. */}
      <ul className="divide-y divide-line overflow-hidden rounded-xl border border-line sm:hidden" data-testid="chapter-cards">
        {visible.map((row) => (
          <li key={row.n} className="flex items-start gap-2 p-3">
            <div className="min-w-0 flex-1">
              <p className="flex items-center gap-2 text-xs text-faint">
                <span className="tabular-nums">#{row.n}</span>
                <span className={cn(
                  "rounded-full border px-1.5 py-0.5 text-xs font-medium",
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
              {logFor === row.n ? (
                <div className="mt-2">
                  <ChapterLogPanel jobId={job.id} n={row.n} />
                </div>
              ) : null}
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
              <button
                className={cn("btn btn-ghost min-h-10 px-2.5 text-xs", logFor === row.n && "text-accent")}
                onClick={() => setLogFor(logFor === row.n ? null : row.n)}
                aria-label={t("Xem log của chương này")}
                aria-expanded={logFor === row.n}
                title={t("Xem log của chương này")}
              >
                <ScrollText className="h-4 w-4" />
              </button>
            </div>
          </li>
        ))}
      </ul>

      <div className="hidden overflow-x-auto rounded-xl border border-line sm:block">
        <table className="w-full min-w-[34rem] border-collapse text-xs">
          <thead className="bg-surface-2/60 text-left text-xs uppercase tracking-wide text-faint">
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
              <Fragment key={row.n}>
              <tr className="border-t border-line/70 align-middle hover:bg-surface-2/40">
                <td className="px-3 py-1.5 tabular-nums text-faint">{row.n}</td>
                <td className="max-w-[22rem] truncate px-3 py-1.5 text-ink" title={row.title}>{row.title || "—"}</td>
                <td className="px-3 py-1.5 text-right tabular-nums text-muted">{row.chars ? row.chars.toLocaleString() : "—"}</td>
                <td className="px-3 py-1.5">
                  <span className={cn(
                    "rounded-full border px-1.5 py-0.5 text-xs font-medium",
                    row.translated
                      ? "border-ok/25 bg-ok/12 text-ok"
                      : "border-line bg-surface-2 text-faint",
                  )}>
                    {row.translated ? t("Đã dịch") : t("Chưa dịch")}
                  </span>
                </td>
                <td className="px-3 py-1.5">
                  {row.audio_pieces ? (
                    <span className="inline-flex items-center gap-1 text-xs text-accent" title={`${row.audio_pieces} ${t("đoạn")} · ${formatBytes(row.audio_bytes)}`}>
                      <Headphones className="h-3 w-3" /> {formatBytes(row.audio_bytes)}
                    </span>
                  ) : <span className="text-xs text-faint">—</span>}
                </td>
                <td className="px-3 py-1.5">
                  <div className="flex items-center justify-end gap-1">
                    {row.translated && output ? (
                      <Link
                        className="btn btn-ghost h-8 w-8 px-0"
                        to={`/read?path=${encodeURIComponent(output)}&n=${row.n}`}
                        title={t("Đọc chương này")}
                      >
                        <BookOpen className="h-3 w-3" />
                      </Link>
                    ) : null}
                    {job.params.input ? (
                      <Link
                        className="btn btn-ghost h-8 w-8 px-0"
                        to={`/jobs/new?input=${encodeURIComponent(String(job.params.input))}&output=${encodeURIComponent(output)}&from=${row.n}`}
                        title={t("Dịch lại từ chương này")}
                      >
                        <RotateCcw className="h-3 w-3" />
                      </Link>
                    ) : null}
                    <button
                      className={cn("btn btn-ghost h-8 w-8 px-0", logFor === row.n && "text-accent")}
                      onClick={() => setLogFor(logFor === row.n ? null : row.n)}
                      title={t("Xem log của chương này")}
                      aria-expanded={logFor === row.n}
                    >
                      <ScrollText className="h-3 w-3" />
                    </button>
                  </div>
                </td>
              </tr>
              {logFor === row.n ? (
                <tr className="border-t border-line/40 bg-surface-2/30">
                  <td className="px-3 py-2" colSpan={6}>
                    <ChapterLogPanel jobId={job.id} n={row.n} />
                  </td>
                </tr>
              ) : null}
              </Fragment>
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
