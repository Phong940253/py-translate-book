import { useMemo, useState } from "react";
import { BarChart3, BookOpen, Clock3, Flame, RotateCcw, TimerReset, Trash2 } from "lucide-react";
import { clearReadingStats, formatReadingDuration, getReadingStats, readingDayKey, type ReadingDay } from "../../lib/readingStats";

function dateLabel(key: string) {
  return new Intl.DateTimeFormat("vi-VN", { weekday: "short", day: "numeric", month: "numeric" })
    .format(new Date(`${key}T12:00:00`));
}

function daysFor(period: number, days: Record<string, ReadingDay>) {
  const result: Array<{ key: string; value: ReadingDay }> = [];
  for (let index = period - 1; index >= 0; index -= 1) {
    const date = new Date();
    date.setHours(12, 0, 0, 0);
    date.setDate(date.getDate() - index);
    const key = readingDayKey(date.getTime());
    result.push({ key, value: days[key] ?? { seconds: 0, sessions: 0, chapters: 0, books: [] } });
  }
  return result;
}

export function StatisticsPage() {
  const [period, setPeriod] = useState(30);
  const [revision, setRevision] = useState(0);
  const stats = useMemo(() => getReadingStats(), [revision]);
  const days = useMemo(() => daysFor(period, stats.days), [period, stats.days]);
  const seconds = days.reduce((sum, day) => sum + day.value.seconds, 0);
  const sessions = days.reduce((sum, day) => sum + day.value.sessions, 0);
  const chapters = days.reduce((sum, day) => sum + day.value.chapters, 0);
  const maxSeconds = Math.max(1, ...days.map((day) => day.value.seconds));
  const streak = (() => {
    let count = 0;
    for (let index = 0; index < 365; index += 1) {
      const date = new Date();
      date.setHours(12, 0, 0, 0);
      date.setDate(date.getDate() - index);
      if (!stats.days[readingDayKey(date.getTime())]?.seconds) break;
      count += 1;
    }
    return count;
  })();
  const books = Object.values(stats.books).sort((a, b) => b.lastReadAt - a.lastReadAt);

  const reset = () => {
    if (!window.confirm("Xóa toàn bộ thống kê đọc? Vị trí đọc và thư viện không bị ảnh hưởng.")) return;
    clearReadingStats();
    setRevision((value) => value + 1);
  };

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="label">KOReader-style</p>
          <h1 className="mt-1 text-3xl font-bold tracking-tight text-ink">Thống kê đọc</h1>
          <p className="mt-2 text-sm text-muted">Theo dõi thói quen đọc trên thiết bị này.</p>
        </div>
        <button type="button" className="btn btn-ghost text-red-400" onClick={reset}><Trash2 className="h-4 w-4" /> Xóa dữ liệu</button>
      </header>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {[
          { label: "Thời gian đọc", value: formatReadingDuration(seconds), icon: Clock3 },
          { label: "Phiên đọc", value: sessions, icon: TimerReset },
          { label: "Chương đã đọc", value: chapters, icon: BookOpen },
          { label: "Chuỗi hiện tại", value: `${streak} ngày`, icon: Flame },
        ].map(({ label, value, icon: Icon }) => (
          <div className="card p-4 sm:p-5" key={label}>
            <Icon className="h-5 w-5 text-accent" />
            <p className="mt-4 text-[11px] uppercase tracking-[0.1em] text-faint">{label}</p>
            <p className="mt-1 text-2xl font-bold text-ink">{value}</p>
          </div>
        ))}
      </div>

      <section className="card p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 font-semibold text-ink"><BarChart3 className="h-4 w-4 text-accent" /> Thời gian đọc mỗi ngày</h2>
          <div className="flex rounded-lg bg-surface-2 p-1">
            {[7, 30, 90].map((value) => (
              <button key={value} type="button" onClick={() => setPeriod(value)} className={`rounded-md px-3 py-1.5 text-xs ${period === value ? "bg-accent text-accent-ink" : "text-muted"}`}>
                {value} ngày
              </button>
            ))}
          </div>
        </div>
        <div className="mt-6 flex h-48 items-end gap-1.5 overflow-x-auto sm:gap-2">
          {days.map((day) => (
            <div className="group flex h-full min-w-5 flex-1 flex-col items-center justify-end gap-2 sm:min-w-7" key={day.key} title={`${dateLabel(day.key)}: ${formatReadingDuration(day.value.seconds)}`}>
              <div className="w-full rounded-t-md bg-accent/80 transition group-hover:bg-accent" style={{ height: `${Math.max(day.value.seconds ? 4 : 1, (day.value.seconds / maxSeconds) * 100)}%` }} />
              {(period <= 7 || day.key.endsWith("-01") || day.key.endsWith("-15")) && <span className="whitespace-nowrap text-[9px] text-faint">{dateLabel(day.key)}</span>}
            </div>
          ))}
        </div>
      </section>

      <section className="card overflow-hidden">
        <div className="flex items-center justify-between border-b border-line p-5">
          <h2 className="font-semibold text-ink">Sách đã đọc</h2>
          <span className="text-xs text-faint">{books.length} sách</span>
        </div>
        {books.length ? (
          <ul className="divide-y divide-line">
            {books.map((book) => (
              <li className="flex items-center gap-3 px-5 py-4" key={book.path}>
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent-soft text-accent"><BookOpen className="h-5 w-5" /></span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-ink">{book.title}</p>
                  <p className="mt-1 text-xs text-muted">{formatReadingDuration(book.seconds)} · {book.sessions} phiên · chương {book.lastChapter}/{book.totalChapters || "?"}</p>
                </div>
                <span className="hidden text-xs text-faint sm:block">{new Intl.DateTimeFormat("vi-VN", { dateStyle: "medium" }).format(book.lastReadAt)}</span>
              </li>
            ))}
          </ul>
        ) : <div className="p-8 text-center text-sm text-muted">Chưa có dữ liệu. Mở một cuốn sách để bắt đầu.</div>}
      </section>
    </div>
  );
}
