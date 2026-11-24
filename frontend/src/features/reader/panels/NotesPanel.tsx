/** Highlights, notes and pinned lines of the open book. */
import { useMemo, useState } from "react";
import { Bookmark, Download, Highlighter, Search, StickyNote, Trash2, X } from "lucide-react";
import { cn } from "../../../lib/cn";
import { confirmAction, promptText } from "../../../lib/dialog";
import type { UseMutationResult } from "@tanstack/react-query";
import type { Annotation } from "../../../lib/api";
import { ReaderPanel } from "../ReaderPanel";
import * as Dialog from "@radix-ui/react-dialog";
import { t } from "../../../lib/i18n";
import { annotationColors } from "./annotationColors";
import type { Bookmark as PinnedLine } from "../hooks/useReaderBookmarks";

/** Markdown of the entries currently listed, for studying away from the app. */
export function notesMarkdown(
  anns: Annotation[],
  bookmarks: PinnedLine[],
  chapterTitle: (ch: number) => string = (ch) => `Chương ${ch}`,
) {
  const lines: string[] = ["# Ghi chú & đánh dấu", ""];
  const rows = [
    ...anns.map((ann) => ({ ch: ann.ch, text: ann.quote, note: ann.note, kind: "highlight" as const })),
    ...bookmarks.map((mark) => ({ ch: mark.ch, text: mark.quote || "", note: mark.note, kind: "bookmark" as const })),
  ].sort((a, b) => a.ch - b.ch);
  for (const row of rows) {
    lines.push(`## ${chapterTitle(row.ch)}`);
    if (row.text) lines.push(`> ${String(row.text).replace(/\n+/g, " ").trim()}`);
    if (row.note) lines.push("", row.note);
    if (row.kind === "bookmark") lines.push("", "_Đã ghim_");
    lines.push("");
  }
  return lines.join("\n");
}

export function NotesPanel({
  anns,
  bookmarks,
  annOpen,
  setAnnOpen,
  deleteAnn,
  editAnn,
  jumpToAnnotation,
  removeBookmark,
  jumpToBookmark,
  chapterTitle,
}: {
  annOpen: boolean;
  setAnnOpen: (open: boolean) => void;
  anns: Annotation[];
  bookmarks: PinnedLine[];
  deleteAnn: UseMutationResult<unknown, Error, string>;
  editAnn: UseMutationResult<unknown, Error, Annotation>;
  jumpToAnnotation: (ann: Annotation) => void;
  removeBookmark: (id: string) => void;
  jumpToBookmark: (mark: PinnedLine) => void;
  chapterTitle: (ch: number) => string;
}) {
  const [query, setQuery] = useState("");
  const [color, setColor] = useState<string | null>(null);
  const [tab, setTab] = useState<"marks" | "pins">("marks");

  const needle = query.trim().toLowerCase();
  const matches = (text?: string | null) => !needle || String(text || "").toLowerCase().includes(needle);
  const visibleAnns = useMemo(
    () => anns
      .filter((ann) => (!color || ann.color === color) && (matches(ann.quote) || matches(ann.note)))
      .sort((a, b) => (a.ch - b.ch) || String(a.id).localeCompare(String(b.id))),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [anns, color, needle],
  );
  const visiblePins = useMemo(
    () => bookmarks
      .filter((mark) => matches(mark.quote) || matches(mark.note))
      .sort((a, b) => (a.ch - b.ch) || (b.at - a.at)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [bookmarks, needle],
  );

  const exportAll = () => {
    const markdown = notesMarkdown(visibleAnns, visiblePins, chapterTitle);
    const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "ghi-chu.md";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <>
      {/* Annotations */}
      <ReaderPanel
        open={annOpen}
        onOpenChange={setAnnOpen}
        modal={false}
        contentClassName="fixed inset-x-0 bottom-0 top-24 z-[110] flex flex-col border-t border-line bg-surface shadow-dialog outline-none sm:inset-x-auto sm:inset-y-auto sm:right-0 sm:top-14 sm:h-[calc(100dvh-3.5rem)] sm:w-[min(94vw,25rem)] sm:border-l sm:border-t-0"
        overlayClassName="fixed inset-x-0 bottom-0 top-24 z-40 bg-black/55 backdrop-blur-sm sm:top-14"
        motion="right"
        drag
      >
        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div><Dialog.Title className="flex items-center gap-2 text-base font-semibold text-ink"><StickyNote className="h-4 w-4 text-accent" /> {t("Ghi chú & đánh dấu")}</Dialog.Title><Dialog.Description className="mt-0.5 text-xs text-muted">{anns.length} mục · {bookmarks.length} ghim · bôi đen chữ để thêm mới</Dialog.Description></div>
          <Dialog.Close asChild><button className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng")}><X className="h-5 w-5" /></button></Dialog.Close>
        </div>
        <div className="space-y-2 border-b border-line px-4 py-3">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
            <input
              className="input pl-9"
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={t("Tìm trong ghi chú…")}
              aria-label={t("Tìm trong ghi chú")}
            />
          </div>
          <div className="flex items-center gap-1.5">
            {annotationColors.map((item) => (
              <button
                key={item.id}
                type="button"
                className={cn(
                  "focus-ring h-6 w-6 rounded-full border-2",
                  item.className,
                  color === item.id ? "border-ink" : "border-transparent",
                )}
                aria-pressed={color === item.id}
                aria-label={`Lọc ${item.label}`}
                title={`Lọc ${item.label}`}
                onClick={() => setColor((prev) => (prev === item.id ? null : item.id))}
              />
            ))}
            <span className="ml-auto flex gap-1">
              <button
                className={cn("btn min-h-7 px-2 text-xs", tab === "marks" ? "btn-primary" : "btn-ghost")}
                aria-label={t("Đánh dấu")}
                onClick={() => setTab("marks")}
              >
                <Highlighter className="h-3.5 w-3.5" /> {visibleAnns.length}
              </button>
              <button
                className={cn("btn min-h-7 px-2 text-xs", tab === "pins" ? "btn-primary" : "btn-ghost")}
                aria-label={t("Ghim")}
                onClick={() => setTab("pins")}
              >
                <Bookmark className="h-3.5 w-3.5" /> {visiblePins.length}
              </button>
              <button
                className="btn btn-ghost min-h-7 px-2 text-xs"
                onClick={exportAll}
                disabled={!visibleAnns.length && !visiblePins.length}
                title={t("Xuất Markdown")}
                aria-label={t("Xuất Markdown")}
              >
                <Download className="h-3.5 w-3.5" />
              </button>
            </span>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          {tab === "pins" ? (
            visiblePins.length ? (
              <div className="space-y-2">
                {visiblePins.map((mark) => (
                  <article key={mark.id} className="rounded-xl border border-line bg-surface-2/50 p-3">
                    <div className="flex items-start gap-2">
                      <Bookmark className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
                      <button className="min-w-0 flex-1 text-left" onClick={() => jumpToBookmark(mark)}>
                        <p className="text-xs font-medium text-ink">{chapterTitle(mark.ch)}</p>
                        <p className="mt-0.5 line-clamp-2 text-xs text-muted">{mark.quote || t("Đầu chương")}</p>
                      </button>
                      <button className="focus-ring flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-danger" onClick={() => removeBookmark(mark.id)} aria-label={t("Bỏ ghim")}>
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            ) : <p className="p-6 text-center text-sm text-muted">{t("Chưa ghim trang nào. Bấm B (hoặc nút Ghim) để giữ chỗ đang đọc.")}</p>
          ) : !visibleAnns.length ? <p className="p-6 text-center text-sm text-muted">{t("Chưa có ghi chú. Bôi đen một đoạn trong chương để đánh dấu.")}</p> : (
            <div className="space-y-2">
              {visibleAnns.map((ann) => (
                <article key={ann.id || `${ann.ch}-${ann.quote}`} className="rounded-xl border border-line bg-surface-2/50 p-3">
                  <div className="flex items-start gap-2">
                    <span className={cn("mt-1 h-3 w-3 shrink-0 rounded-full", annotationColors.find((color) => color.id === ann.color)?.className || "bg-yellow-400")} />
                    <button className="min-w-0 flex-1 text-left" onClick={() => jumpToAnnotation(ann)}>
                      <p className="text-xs font-medium text-ink">{chapterTitle(ann.ch)}</p>
                      <p className="mt-0.5 line-clamp-3 text-xs text-muted">{ann.quote}</p>
                      {ann.note ? <p className="mt-1 text-xs text-ink">“{ann.note}”</p> : null}
                    </button>
                    <button className="focus-ring flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" onClick={() => void promptText({ title: t("Sửa ghi chú"), defaultValue: ann.note || "" }).then((note) => { if (note != null) editAnn.mutate({ ...ann, note: String(note) }); })} aria-label={t("Sửa ghi chú")}>
                      <StickyNote className="h-3.5 w-3.5" />
                    </button>
                    <button className="focus-ring flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-danger" onClick={() => void confirmAction({ title: t("Xoá đánh dấu này?") }).then((ok) => { if (ok && ann.id) deleteAnn.mutate(ann.id); })} aria-label={t("Xoá đánh dấu")}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </div>
      </ReaderPanel>
    </>
  );
}
