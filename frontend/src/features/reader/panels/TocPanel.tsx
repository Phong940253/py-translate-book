/** Table of contents: search within titles, and the chapter list. */
import { BookOpen, Search, X } from "lucide-react";
import { cn } from "../../../lib/cn";
import type { ReaderMeta, ReaderTocNode } from "../../../lib/api";
import type { useReaderSearch } from "../hooks/useReaderSearch";
import { ReaderPanel } from "../ReaderPanel";
import * as Dialog from "@radix-ui/react-dialog";
import type { PanelName } from "./PanelName";
import { t } from "../../../lib/i18n";

export function TocPanel({
  tocOpen,
  setTocOpen,
  tocQuery,
  setTocQuery,
  tocListRef,
  filteredChapters,
  chapter,
  goChapter,
  total,
  meta,
  openPanel,
  search,
  marks,
  continueChapter,
  eta,
}: {
  tocOpen: boolean;
  setTocOpen: (open: boolean) => void;
  tocQuery: string;
  setTocQuery: (value: string) => void;
  tocListRef: React.RefObject<HTMLDivElement | null>;
  filteredChapters: ReaderTocNode[];
  chapter: number | null;
  goChapter: (n: number) => void;
  total: number;
  meta?: ReaderMeta;
  openPanel: (panel: PanelName | null) => void;
  search: ReturnType<typeof useReaderSearch>;
  /** Per-chapter read marks from the reader's own statistics. */
  marks: Record<number, "done" | "started">;
  /** First chapter not finished yet, offered as "continue". */
  continueChapter: number | null;
  /** Time left in the book, already formatted ("2g 40p"). */
  eta: string | null;
}) {
  return (
    <>
      {/* TOC */}
      <ReaderPanel
        open={tocOpen}
        onOpenChange={(open) => { setTocOpen(open); if (open) setTocQuery(""); }}
        modal={false}
        contentClassName="fixed inset-x-0 bottom-0 top-24 z-[110] flex flex-col border-t border-line bg-surface shadow-dialog outline-none sm:inset-x-auto sm:inset-y-auto sm:right-0 sm:top-14 sm:h-[calc(100dvh-3.5rem)] sm:w-[min(92vw,25rem)] sm:border-l sm:border-t-0"
        overlayClassName="fixed inset-x-0 bottom-0 top-24 z-40 bg-black/55 backdrop-blur-sm sm:top-14"
        motion="right"
        drag
      >
        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div>
            <Dialog.Title className="text-base font-semibold text-ink">Mục lục</Dialog.Title>
            <Dialog.Description className="mt-0.5 text-xs text-muted">
              {total} chương · {meta?.title}
              {eta ? <span className="text-faint"> · còn ~{eta}</span> : null}
            </Dialog.Description>
          </div>
          <Dialog.Close asChild>
            <button className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted transition-colors hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng mục lục")}><X className="h-5 w-5" /></button>
          </Dialog.Close>
        </div>
        <div className="border-b border-line p-4">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
            <input className="input pl-9" type="search" placeholder={t("Tìm chương…")} value={tocQuery} onChange={(event) => setTocQuery(event.target.value)} autoFocus />
          </div>
          <button className="btn btn-ghost mt-2 w-full justify-start text-xs" onClick={() => openPanel("search")}>
            <Search className="h-3.5 w-3.5" /> Tìm trong toàn bộ sách
          </button>
          {continueChapter != null && continueChapter !== chapter ? (
            <button
              className="btn btn-ghost mt-1 w-full justify-start text-xs text-accent"
              data-testid="toc-continue"
              onClick={() => { goChapter(continueChapter); setTocOpen(false); }}
            >
              <BookOpen className="h-3.5 w-3.5" /> Tiếp tục chương chưa đọc: {continueChapter}
            </button>
          ) : null}
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-2" ref={tocListRef}>
          {filteredChapters.length ? (
            <ol className="space-y-0.5">
              {filteredChapters.map((item) => (
                <li key={item.n}>
                  <button
                    data-ch={item.n}
                    data-read={marks[item.n as number] || "new"}
                    className={cn(
                      "flex w-full items-start gap-3 rounded-xl px-3 py-2.5 text-left text-sm transition-colors duration-150",
                      item.n === chapter
                        ? "bg-accent-soft font-semibold text-accent"
                        : "text-muted hover:bg-surface-2 hover:text-ink",
                    )}
                    onClick={() => { if (item.n != null) goChapter(item.n); setTocOpen(false); }}
                  >
                    <span className="mt-0.5 w-8 shrink-0 text-right text-xs tabular-nums text-faint">{item.n}</span>
                    <span className="min-w-0 flex-1">{item.title || `Chương ${item.n}`}</span>
                    {marks[item.n as number] === "done" ? (
                      <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-accent/60" title={t("Đã đọc")} aria-label={t("Đã đọc")} />
                    ) : marks[item.n as number] === "started" ? (
                      <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full border border-accent/60" title={t("Đang đọc")} aria-label={t("Đang đọc")} />
                    ) : null}
                  </button>
                </li>
              ))}
            </ol>
          ) : <p className="p-6 text-center text-sm text-muted">{t("Không có chương phù hợp.")}</p>}
        </div>
      </ReaderPanel>
    </>
  );
}
