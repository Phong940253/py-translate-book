import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3, BookOpen, ChevronRight, Clock3, Flame, ListTree, RotateCcw, TimerReset, Trash2, TrendingUp } from "lucide-react";
import {
  bestDay,
  bookSummaries,
  chapterRows,
  chartScale,
  clearReadingStats,
  dayWindow,
  formatClock,
  formatReadingDuration,
  getReadingStats,
  labelIndices,
  mergeReadingStats,
  pushReadingStats,
  readingDayKey,
  streakDays,
  totals,
} from "../../lib/readingStats";
import { getReadingStatsRemote } from "../../lib/api";
import { cn } from "../../lib/cn";
import { t } from "../../lib/i18n";
import { confirmAction } from "../../lib/dialog";
import { useToast } from "../../lib/toast";

function dayLabel(key: string, short = false) {
  const date = new Date(`${key}T12:00:00`);
  return short
    ? new Intl.DateTimeFormat("vi-VN", { day: "numeric", month: "numeric" }).format(date)
    : new Intl.DateTimeFormat("vi-VN", { weekday: "short", day: "numeric", month: "numeric" }).format(date);
}

function dateTime(ms: number) {
  if (!ms) return "—";
  return new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short" }).format(ms);
}

export function StatisticsPage() {
  const toast = useToast();
  const [period, setPeriod] = useState(30);
  const [revision, setRevision] = useState(0);
  const [openBook, setOpenBook] = useState<string | null>(null);
  const local = useMemo(() => getReadingStats(), [revision]);
  // Reading stats are per browser; the server keeps one copy per device so a
  // phone and a desktop can share one chart. localhost with no sync yet just
  // keeps the local numbers.
  const remote = useQuery({ queryKey: ["reading-stats"], queryFn: getReadingStatsRemote, staleTime: 30_000 });
  const queryClient = useQueryClient();
  // The merge below takes the larger of the two copies per day/book, so a device
  // that has just cleaned its own numbers would keep seeing the old inflated ones
  // from the server until the next refetch. Push, then refetch.
  useEffect(() => {
    void pushReadingStats(local).then(() => queryClient.invalidateQueries({ queryKey: ["reading-stats"] }));
  }, [local, queryClient]);
  const stats = useMemo(() => mergeReadingStats(local, remote.data), [local, remote.data]);
  const days = useMemo(() => dayWindow(stats, period), [period, stats]);
  const sum = totals(days);
  const maxSeconds = days.reduce((max, day) => Math.max(max, day.value.seconds || 0), 0);
  const scale = chartScale(maxSeconds);
  const labels = labelIndices(days.length, period <= 7 ? 7 : 8);
  const streak = useMemo(() => streakDays(stats), [stats]);
  const best = bestDay(days);
  const books = useMemo(() => bookSummaries(stats), [stats]);
  const totalSeconds = books.reduce((value, book) => value + book.seconds, 0);
  const chapterRowsFor = useMemo(
    () => (openBook ? chapterRows(stats, openBook) : []),
    [openBook, stats],
  );
  const busiestChapters = useMemo(() => {
    const rows = books.flatMap((book) =>
      chapterRows(stats, book.path).map((row) => ({ ...row, bookTitle: book.title, path: book.path })),
    );
    return rows.sort((a, b) => b.seconds - a.seconds).slice(0, 8);
  }, [books, stats]);

  const reset = async () => {
    const ok = await confirmAction({
      title: t("Xoá toàn bộ thống kê đọc?"),
      description: t("Vị trí đọc và thư viện không bị ảnh hưởng."),
      confirmLabel: t("Xoá thống kê"),
      danger: true,
    });
    if (!ok) return;
    const cleared = clearReadingStats();
    setRevision((value) => value + 1);
    setOpenBook(null);
    toast.success(t("Đã xoá thống kê đọc trên trình duyệt này."));
    await cleared;
    await queryClient.invalidateQueries({ queryKey: ["reading-stats"] });
  };

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="label">KOReader-style</p>
          <h1 className="page-title mt-1">{t("Thống kê đọc")}</h1>
          <p className="mt-2 min-h-10 text-sm text-muted sm:min-h-0">
            {t("Thói quen đọc của bạn, gộp từ mọi thiết bị đã đồng bộ.")}
            {(remote.data?.devices ?? 0) > 1 ? ` · ${t("{n} thiết bị", { n: remote.data!.devices })}` : ""}
          </p>
        </div>
        <button type="button" className="btn btn-ghost text-danger" onClick={reset}><Trash2 className="h-4 w-4" /> Xóa dữ liệu</button>
      </header>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {[
          { label: `${period} ngày qua`, value: formatReadingDuration(sum.seconds), icon: Clock3, note: `${formatClock(sum.seconds)} tổng cộng` },
          { label: t("Trung bình / ngày"), value: formatReadingDuration(sum.seconds / Math.max(1, period)), icon: TrendingUp, note: `${sum.sessions} phiên đọc` },
          { label: t("Ngày đọc nhiều nhất"), value: best ? formatReadingDuration(best.value.seconds) : "—", icon: BarChart3, note: best ? dayLabel(best.key) : t("chưa có dữ liệu") },
          { label: t("Chuỗi hiện tại"), value: `${streak} ngày`, icon: Flame, note: `${sum.chapters} chương đã đọc` },
        ].map(({ label, value, icon: Icon, note }) => (
          <div className="card p-4 sm:p-5" key={label}>
            <Icon className="h-5 w-5 text-accent" />
            <p className="mt-4 text-xs uppercase tracking-[0.1em] text-faint">{label}</p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-ink">{value}</p>
            <p className="mt-1 truncate text-xs text-faint" title={note}>{note}</p>
          </div>
        ))}
      </div>

      <section className="card p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 font-semibold text-ink"><BarChart3 className="h-4 w-4 text-accent" /> {t("Thời gian đọc mỗi ngày")}</h2>
          <div className="flex rounded-lg bg-surface-2 p-1">
            {[7, 30, 90].map((value) => (
              <button key={value} type="button" onClick={() => setPeriod(value)} className={`rounded-md px-3 py-1.5 text-xs ${period === value ? "bg-accent text-accent-ink" : "text-muted"}`}>
                {value} ngày
              </button>
            ))}
          </div>
        </div>

        {/* Plot area: Y ticks on their own column, bars, then the x labels in a
            separate row so a label can never sit on top of a bar. */}
        <div className="mt-6 flex gap-2">
          <div className="flex h-48 w-12 shrink-0 flex-col justify-between pb-0 text-right text-xs leading-none text-faint">
            {scale.ticks.map((tick) => <span key={tick.value}>{tick.label}</span>)}
          </div>
          <div className="relative min-w-0 flex-1">
            <div className="pointer-events-none absolute inset-0 flex flex-col justify-between">
              {scale.ticks.map((tick, index) => (
                <span key={tick.value} className={cn("block border-t border-line/60", index === scale.ticks.length - 1 && "border-line-strong")} />
              ))}
            </div>
            <div className="relative flex h-48 items-end gap-[2px] overflow-hidden sm:gap-1">
              {days.map((day) => {
                const seconds = day.value.seconds || 0;
                const height = seconds ? Math.max(3, (seconds / scale.top) * 100) : 0;
                return (
                  <div
                    key={day.key}
                    className="group relative flex h-full flex-1 items-end"
                    title={`${dayLabel(day.key)}: ${formatReadingDuration(seconds)} · ${day.value.sessions} phiên · ${day.value.chapters} chương`}
                  >
                    <div
                      className={cn("w-full rounded-t bg-accent/75 transition group-hover:bg-accent", !seconds && "bg-line")}
                      style={{ height: `${seconds ? height : 2}%` }}
                    />
                    {seconds ? (
                      <span className="pointer-events-none absolute -top-1 left-1/2 hidden -translate-x-1/2 whitespace-nowrap rounded bg-surface-3 px-1.5 py-0.5 text-xs font-medium text-ink shadow group-hover:block">
                        {formatReadingDuration(seconds)}
                      </span>
                    ) : null}
                  </div>
                );
              })}
            </div>
            <div className="mt-2 flex gap-[2px] sm:gap-1">
              {days.map((day, index) => (
                <div key={day.key} className="min-w-0 flex-1 text-center">
                  {labels.includes(index) ? (
                    <span className="block truncate text-xs leading-3 text-faint">{dayLabel(day.key, true)}</span>
                  ) : null}
                </div>
              ))}
            </div>
          </div>
        </div>
        <p className="mt-3 text-xs text-faint">Trục dọc: thời gian đọc mỗi ngày (tối đa {formatReadingDuration(scale.top)}).</p>
      </section>

      <section className="card overflow-hidden">
        <div className="flex items-center justify-between border-b border-line p-5">
          <h2 className="flex items-center gap-2 font-semibold text-ink"><BookOpen className="h-4 w-4 text-accent" /> {t("Thống kê từng sách")}</h2>
          <span className="text-xs text-faint">{books.length} sách · {formatReadingDuration(totalSeconds)}</span>
        </div>
        {books.length ? (
          <ul className="divide-y divide-line">
            {books.map((book) => {
              const isOpen = openBook === book.path;
              return (
                <li key={book.path}>
                  <button
                    type="button"
                    className="flex w-full items-center gap-3 px-5 py-4 text-left hover:bg-surface-2/60"
                    onClick={() => setOpenBook(isOpen ? null : book.path)}
                    aria-expanded={isOpen}
                  >
                    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent-soft text-accent"><BookOpen className="h-5 w-5" /></span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium text-ink">{book.title}</p>
                      <p className="mt-1 text-xs text-muted">
                        {formatReadingDuration(book.seconds)} · {book.percent}% tổng thời gian · {book.sessions} phiên · {book.chapters} {t("chương")}
                      </p>
                      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-surface-3">
                        <div className="h-full rounded-full bg-accent" style={{ width: `${Math.max(2, book.percent)}%` }} />
                      </div>
                    </div>
                    <div className="hidden shrink-0 text-right text-xs text-faint sm:block">
                      <p>{t("Đọc lần cuối")}</p>
                      <p className="mt-0.5 text-muted">{dateTime(book.lastReadAt)}</p>
                      <p className="mt-1">~{formatReadingDuration(book.secondsPerChapter)}/chương</p>
                    </div>
                    <ChevronRight className={cn("h-4 w-4 shrink-0 text-faint transition", isOpen && "rotate-90 text-accent")} />
                  </button>
                  {isOpen ? (
                    <div className="border-t border-line bg-surface-2/30 p-4">
                      <div className="mb-2 flex items-center gap-2 text-xs text-muted">
                        <ListTree className="h-3.5 w-3.5" /> Thời gian theo chương
                        <span className="text-faint">({chapterRowsFor.length} chương có dữ liệu)</span>
                      </div>
                      {chapterRowsFor.length ? (
                        <div className="max-h-72 overflow-y-auto">
                          <table className="w-full text-left text-xs">
                            <thead className="text-xs uppercase tracking-wide text-faint">
                              <tr>
                                <th className="py-1 pr-2 font-medium">{t("Chương")}</th>
                                <th className="py-1 pr-2 font-medium">Thời gian</th>
                                <th className="py-1 pr-2 font-medium">{t("Lượt mở")}</th>
                                <th className="py-1 font-medium">Lần cuối</th>
                              </tr>
                            </thead>
                            <tbody>
                              {chapterRowsFor.map((row) => (
                                <tr key={row.chapter} className="border-t border-line/60">
                                  <td className="py-1.5 pr-2 tabular-nums text-ink">{row.chapter}</td>
                                  <td className="py-1.5 pr-2">
                                    <span className="flex items-center gap-2">
                                      <span className="tabular-nums text-muted">{formatReadingDuration(row.seconds)}</span>
                                      <span className="hidden h-1 w-16 overflow-hidden rounded-full bg-surface-3 sm:block">
                                        <span className="block h-full rounded-full bg-accent/70" style={{ width: `${Math.max(2, Math.round(row.share * 100))}%` }} />
                                      </span>
                                    </span>
                                  </td>
                                  <td className="py-1.5 pr-2 tabular-nums text-muted">{row.visits}</td>
                                  <td className="py-1.5 text-faint">{dateTime(row.lastReadAt)}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      ) : <p className="text-xs text-faint">{t("Chưa ghi nhận thời gian cho chương nào của sách này.")}</p>}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : <div className="p-8 text-center text-sm text-muted">{t("Chưa có dữ liệu. Mở một cuốn sách để bắt đầu.")}</div>}
      </section>

      <section className="card overflow-hidden">
        <div className="flex items-center justify-between border-b border-line p-5">
          <h2 className="flex items-center gap-2 font-semibold text-ink"><TimerReset className="h-4 w-4 text-accent" /> {t("Chương đọc lâu nhất")}</h2>
          <span className="text-xs text-faint">{t("toàn bộ sách")}</span>
        </div>
        {busiestChapters.length ? (
          <ul className="divide-y divide-line">
            {busiestChapters.map((row) => (
              <li key={`${row.path}-${row.chapter}`} className="flex items-center gap-3 px-5 py-3">
                <span className="w-12 shrink-0 text-right text-xs tabular-nums text-faint">#{row.chapter}</span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-xs text-ink">{row.bookTitle}</p>
                  <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-surface-3">
                    <div className="h-full rounded-full bg-accent/70" style={{ width: `${Math.max(2, Math.round(row.share * 100))}%` }} />
                  </div>
                </div>
                <span className="shrink-0 text-xs tabular-nums text-muted">{formatReadingDuration(row.seconds)}</span>
              </li>
            ))}
          </ul>
        ) : <div className="p-8 text-center text-sm text-muted">{t("Chưa có dữ liệu theo chương.")}</div>}
      </section>

      <p className="flex items-center gap-2 text-xs text-faint">
        <RotateCcw className="h-3 w-3" /> Số liệu được lưu trên trình duyệt này (localStorage), mốc ngày {readingDayKey(Date.now())}.
      </p>
    </div>
  );
}
