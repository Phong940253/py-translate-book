import { useQuery } from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import { Link } from "react-router-dom";
import { BookOpen, Headphones, History, Loader2, Settings2, X } from "lucide-react";
import { formatBytes, getLibraryBook, type LibraryBookDetail, type LibraryCard } from "../../lib/api";
import { cn } from "../../lib/cn";
import { t } from "../../lib/i18n";

const statusStyle: Record<string, string> = {
  done: "bg-emerald-500/12 text-emerald-300 border-emerald-500/25",
  partial: "bg-amber-500/12 text-amber-300 border-amber-500/25",
  assumed: "bg-sky-500/12 text-sky-300 border-sky-500/25",
  untranslated: "bg-surface-2 text-muted border-line",
};

const statusLabel: Record<string, string> = {
  done: t("Đã dịch"),
  partial: t("Đang dịch"),
  assumed: t("Bản dịch cũ"),
  untranslated: t("Bản gốc"),
};

export function readPathOf(card: LibraryCard, detail?: LibraryBookDetail | null) {
  // The file the reader actually stopped in, not the file the card prefers.
  if (card.read?.path) return card.read.path;
  const entry = (detail?.entries ?? []).find((item) => item.status === card.preferred?.status) ?? card.preferred;
  return entry?.path ?? card.preferred?.path ?? card.source?.path ?? "";
}

/**
 * Everything the index knows about one book, without leaving the library page.
 *
 * The chapter list is the reason this exists: "Đọc chương này" used to mean
 * opening the reader on chapter 1 and paging forward to where the translation
 * stopped, which for a 900-chapter book is not a real option.
 */
export function BookDrawer({
  card,
  onClose,
}: {
  card: LibraryCard;
  onClose: () => void;
}) {
  const detail = useQuery({
    queryKey: ["library-book", card.book_id],
    queryFn: () => getLibraryBook(card.book_id),
    staleTime: 30_000,
  });

  const read = detail.data?.read;
  const chapters = detail.data?.chapters ?? [];
  const resumeChapter = read?.chapter || 0;
  const entryPath = readPathOf(card, detail.data);
  const doneChapters = chapters.filter((chapter) => chapter.audio).length;

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/70 backdrop-blur-sm" />
        <Dialog.Content
          className="fixed inset-y-0 right-0 z-50 flex w-[calc(100vw-2rem)] max-w-xl flex-col border-l border-line bg-surface shadow-2xl outline-none"
          data-testid="library-drawer"
        >
          <div className="flex items-start gap-3 border-b border-line p-4 pr-12">
            <div className="min-w-0 flex-1">
              <Dialog.Title className="line-clamp-2 text-base font-semibold text-ink">
                {card.title || card.base_name}
              </Dialog.Title>
              <p className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-muted">
                <span className={cn("rounded-full border px-2 py-0.5 font-medium", statusStyle[card.rank] ?? statusStyle.untranslated)}>
                  {statusLabel[card.rank] ?? card.rank}
                </span>
                {card.preferred?.chapters ? <span>{card.preferred.chapters} {t("chương")}</span> : null}
                {card.audio.chapters ? (
                  <span className="flex items-center gap-1">
                    <Headphones className="h-3 w-3" /> {card.audio.chapters} · {formatBytes(card.audio.bytes)}
                  </span>
                ) : null}
                {card.duplicate ? <span className="text-amber-300">{t("Trùng nội dung")}</span> : null}
              </p>
            </div>
            <Dialog.Close asChild>
              <button
                className="absolute right-3 top-3 flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink"
                aria-label={t("Đóng")}
              >
                <X className="h-4 w-4" />
              </button>
            </Dialog.Close>
          </div>

          <div className="flex flex-wrap gap-2 border-b border-line p-3">
            {entryPath ? (
              <Link
                className="btn btn-primary min-h-9 px-3 text-xs"
                to={`/read?path=${encodeURIComponent(entryPath)}${resumeChapter > 1 ? `&n=${resumeChapter}` : ""}`}
              >
                <BookOpen className="h-3.5 w-3.5" />
                {resumeChapter > 1 ? t("Đọc tiếp chương {n}", { n: resumeChapter }) : t("Đọc sách")}
              </Link>
            ) : null}
            {card.source ? (
              <Link
                className="btn btn-secondary min-h-9 px-3 text-xs"
                to={`/jobs/new?input=${encodeURIComponent(card.source.path)}`}
              >
                <Settings2 className="h-3.5 w-3.5" /> {t("Dịch từ bản gốc")}
              </Link>
            ) : null}
          </div>

          <div className="min-h-0 flex-1 overflow-auto">
            {detail.isLoading ? (
              <div className="flex items-center gap-3 p-6 text-sm text-muted">
                <Loader2 className="h-4 w-4 animate-spin text-accent" /> {t("Đang tải sách…")}
              </div>
            ) : detail.isError ? (
              <p className="p-6 text-sm text-danger">
                {detail.error instanceof Error ? detail.error.message : t("Không tải được sách.")}
              </p>
            ) : (
              <>
                {read ? (
                  <div className="border-b border-line p-4">
                    <p className="flex items-center gap-2 text-xs text-muted">
                      <History className="h-3.5 w-3.5" />
                      {t("Đang đọc chương {n}", { n: read.chapter })}
                      {read.at ? ` · ${new Date(read.at * 1000).toLocaleDateString("vi-VN")}` : ""}
                    </p>
                    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-2">
                      <div className="h-full rounded-full bg-accent" style={{ width: `${Math.max(2, Math.min(100, read.pct))}%` }} />
                    </div>
                  </div>
                ) : null}

                {detail.data?.jobs?.length ? (
                  <div className="border-b border-line p-4">
                    <h3 className="text-xs font-semibold uppercase tracking-wide text-faint">{t("Lần dịch")}</h3>
                    <ul className="mt-2 space-y-1.5">
                      {(detail.data.jobs ?? []).map((job) => (
                        <li key={job.id} className="flex items-center gap-2 text-[11px] text-muted">
                          <Link className="font-mono text-accent hover:underline" to={`/jobs/${job.id}`}>
                            {job.id.slice(0, 8)}
                          </Link>
                          <span>{jsStatus(job.status)}</span>
                          <span className="text-faint">
                            {job.last_completed ?? 0}/{job.total_chapters ?? "?"}
                          </span>
                          {job.error ? <span className="truncate text-danger" title={job.error}>{job.error}</span> : null}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}

                <div className="p-4">
                  <h3 className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-faint">
                    <span>{t("Chương")}</span>
                    {doneChapters ? <span className="normal-case text-muted">{doneChapters} {t("có audio")}</span> : null}
                  </h3>
                  {!chapters.length ? (
                    <p className="mt-2 text-xs text-muted">{t("Chưa có danh sách chương.")}</p>
                  ) : (
                    <ul className="mt-2 divide-y divide-line/60">
                      {chapters.map((chapter) => (
                        <li key={chapter.n} className="flex items-center gap-2 py-1.5">
                          <span className="w-10 shrink-0 text-right font-mono text-[11px] text-faint">{chapter.n}</span>
                          <span className="min-w-0 flex-1 truncate text-[12px] text-ink" title={chapter.title}>
                            {chapter.title || t("Chương {n}", { n: chapter.n })}
                          </span>
                          {chapter.audio ? (
                            <Headphones className="h-3 w-3 shrink-0 text-emerald-300" aria-label={t("Đã có audio")} />
                          ) : null}
                          {entryPath ? (
                            <Link
                              className="shrink-0 text-[11px] text-accent hover:underline"
                              to={`/read?path=${encodeURIComponent(entryPath)}&n=${chapter.n}`}
                            >
                              {t("Đọc")}
                            </Link>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </>
            )}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function jsStatus(status: string) {
  const map: Record<string, string> = {
    done: t("xong"),
    running: t("đang chạy"),
    error: t("lỗi"),
    stopped: t("đã dừng"),
    interrupted: t("gián đoạn"),
    queued: t("chờ"),
  };
  return map[status] ?? status;
}
