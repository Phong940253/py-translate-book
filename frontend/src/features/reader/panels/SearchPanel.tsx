/** Search the book or the open chapter, and walk the hits. */
import { Loader2, Search, X } from "lucide-react";
import { cn } from "../../../lib/cn";
import { clearQueryMarks, focusQueryHit } from "../readerDom";
import type { ReaderMeta } from "../../../lib/api";
import type { useReaderSearch } from "../hooks/useReaderSearch";
import { ReaderPanel } from "../ReaderPanel";
import * as Dialog from "@radix-ui/react-dialog";
import { t } from "../../../lib/i18n";

export function SearchPanel({
  searchOpen,
  setSearchOpen,
  chapter,
  frameRef,
  meta,
  search,
}: {
  searchOpen: boolean;
  setSearchOpen: (open: boolean) => void;
  chapter: number | null;
  frameRef: React.RefObject<HTMLIFrameElement | null>;
  meta?: ReaderMeta;
  search: ReturnType<typeof useReaderSearch>;
}) {
  return (
    <>
      {/* Search */}
      <ReaderPanel
        open={searchOpen}
        onOpenChange={setSearchOpen}
        modal={false}
        contentClassName="fixed left-1/2 top-24 z-[110] flex max-h-[calc(100dvh-6rem)] w-[calc(100vw-1.5rem)] max-w-2xl -translate-x-1/2 flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-dialog outline-none sm:top-[8vh] sm:max-h-[84dvh]"
        overlayClassName="fixed inset-x-0 bottom-0 top-24 z-40 bg-black/55 backdrop-blur-sm sm:top-14"
        motion="center"
      >
        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div><Dialog.Title className="text-base font-semibold text-ink">{t("Tìm trong sách")}</Dialog.Title><Dialog.Description className="mt-0.5 text-xs text-muted">{meta?.title}</Dialog.Description></div>
          <Dialog.Close asChild><button className="flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng")}><X className="h-4 w-4" /></button></Dialog.Close>
        </div>
        <form className="space-y-3 border-b border-line p-4" onSubmit={(event) => { event.preventDefault(); void search.run(); }}>
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
            <input className="input pl-9" autoFocus type="search" placeholder={t("Nhập từ hoặc câu…")} value={search.q} onChange={(event) => search.setQ(event.target.value)} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className={cn("btn min-h-8 px-3 text-xs", search.scope === "book" ? "btn-primary" : "btn-ghost")} onClick={() => search.setScope("book")}>{t("Toàn sách")}</button>
            <button type="button" className={cn("btn min-h-8 px-3 text-xs", search.scope === "chapter" ? "btn-primary" : "btn-ghost")} onClick={() => search.setScope("chapter")}>{t("Chương này")}</button>
            <button className="btn btn-secondary ml-auto min-h-8 px-3 text-xs" type="submit" disabled={search.busy || !search.q.trim()}>{search.busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null} Tìm</button>
            {search.chapterHits.length ? <button type="button" className="btn btn-ghost min-h-8 px-2 text-xs" onClick={() => { clearQueryMarks(frameRef.current?.contentDocument); search.reset(true); }}>{t("Xoá dấu")}</button> : null}
          </div>
        </form>
        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          {search.scope === "chapter" && search.chapterHits.length ? (
            <div className="mb-3 flex items-center gap-2 text-xs text-muted">
              <span>{search.hitIndex + 1}/{search.chapterHits.length} kết quả trong chương</span>
              <button className="btn btn-ghost min-h-7 px-2 text-xs" onClick={() => { const next = (search.hitIndex - 1 + search.chapterHits.length) % search.chapterHits.length; search.setHitIndex(next); focusQueryHit(search.chapterHits[next]); }}>{t("Trước")}</button>
              <button className="btn btn-ghost min-h-7 px-2 text-xs" onClick={() => { const next = (search.hitIndex + 1) % search.chapterHits.length; search.setHitIndex(next); focusQueryHit(search.chapterHits[next]); }}>Sau</button>
            </div>
          ) : null}
          {search.result && search.scope === "chapter" ? <p className="p-3 text-sm text-muted">{search.result.total ? `${search.result.total} kết quả trong chương.` : "Không tìm thấy."}</p> : null}
          {search.result && search.scope === "book" ? (
            search.result.chapters.length ? (
              <div className="space-y-3">
                <p className="px-2 text-xs text-faint">{search.result.total} kết quả{search.result.truncated ? " (đã giới hạn)" : ""}</p>
                {search.result.chapters.map((item) => (
                  <section key={item.n}>
                    <button className="flex w-full items-center gap-2 rounded-lg bg-surface-2 px-3 py-2 text-left text-sm font-medium text-ink hover:bg-surface-3" onClick={() => search.goto(item.n)}>
                      <span className="text-xs text-faint">{item.n}</span><span className="min-w-0 flex-1 truncate">{item.title}</span><span className="text-xs text-accent">{item.count}</span>
                    </button>
                    <div className="mt-1 space-y-0.5">
                      {item.hits.map((hit) => (
                        <button key={`${item.n}-${hit.off}`} className="line-clamp-2 w-full rounded px-3 py-1.5 text-left text-xs leading-5 text-muted hover:bg-surface-2" onClick={() => search.goto(item.n)}>{hit.snip}</button>
                      ))}
                    </div>
                  </section>
                ))}
              </div>
            ) : <p className="p-3 text-sm text-muted">{t("Không tìm thấy kết quả.")}</p>
          ) : null}
          {!search.result ? <p className="p-4 text-center text-sm text-muted">{t("Tìm theo từ hoặc câu trong toàn bộ sách hoặc chương hiện tại.")}</p> : null}
        </div>
      </ReaderPanel>
    </>
  );
}
