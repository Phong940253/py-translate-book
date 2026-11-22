/** Highlights and notes of the open book, in the order the list came back. */
import { Highlighter, StickyNote, Trash2, X } from "lucide-react";
import { cn } from "../../../lib/cn";
import { confirmAction, promptText } from "../../../lib/dialog";
import type { UseMutationResult } from "@tanstack/react-query";
import type { Annotation } from "../../../lib/api";
import { ReaderPanel } from "../ReaderPanel";
import * as Dialog from "@radix-ui/react-dialog";
import { t } from "../../../lib/i18n";
import { annotationColors } from "./annotationColors";

export function NotesPanel({
  anns,
  annOpen,
  setAnnOpen,
  deleteAnn,
  editAnn,
  jumpToAnnotation,
}: {
  annOpen: boolean;
  setAnnOpen: (open: boolean) => void;
  anns: Annotation[];
  deleteAnn: UseMutationResult<unknown, Error, string>;
  editAnn: UseMutationResult<unknown, Error, Annotation>;
  jumpToAnnotation: (ann: Annotation) => void;
}) {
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
          <div><Dialog.Title className="flex items-center gap-2 text-base font-semibold text-ink"><StickyNote className="h-4 w-4 text-accent" /> {t("Ghi chú & đánh dấu")}</Dialog.Title><Dialog.Description className="mt-0.5 text-xs text-muted">{anns.length} mục · bôi đen chữ để thêm mới</Dialog.Description></div>
          <Dialog.Close asChild><button className="flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng")}><X className="h-5 w-5" /></button></Dialog.Close>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          {!anns.length ? <p className="p-6 text-center text-sm text-muted">{t("Chưa có ghi chú. Bôi đen một đoạn trong chương để đánh dấu.")}</p> : (
            <div className="space-y-2">
              {anns.slice().sort((a, b) => (a.ch - b.ch) || String(a.id).localeCompare(String(b.id))).map((ann) => (
                <article key={ann.id || `${ann.ch}-${ann.quote}`} className="rounded-xl border border-line bg-surface-2/50 p-3">
                  <div className="flex items-start gap-2">
                    <span className={cn("mt-1 h-3 w-3 shrink-0 rounded-full", annotationColors.find((color) => color.id === ann.color)?.className || "bg-yellow-400")} />
                    <button className="min-w-0 flex-1 text-left" onClick={() => jumpToAnnotation(ann)}>
                      <p className="line-clamp-3 text-xs leading-5 text-ink">{ann.quote}</p>
                      <p className="mt-1 text-xs text-faint">Chương {ann.ch}{ann.note ? " · có ghi chú" : ""}</p>
                    </button>
                    <button className="text-faint hover:text-ink" onClick={async () => {
                      if (!ann.id) return;
                      const note = await promptText({
                        title: t("Ghi chú cho đánh dấu"),
                        label: t("Ghi chú"),
                        defaultValue: ann.note || "",
                        multiline: true,
                        confirmLabel: t("Lưu"),
                      });
                      if (note !== null) editAnn.mutate({ ...ann, note });
                    }} aria-label="Sửa ghi chú"><Highlighter className="h-3.5 w-3.5" /></button>
                    <button className="text-faint hover:text-danger" onClick={async () => {
                      if (!ann.id) return;
                      const ok = await confirmAction({
                        title: t("Xoá đánh dấu này?"),
                        description: ann.quote,
                        confirmLabel: t("Xoá"),
                        danger: true,
                      });
                      if (ok) deleteAnn.mutate(ann.id);
                    }} aria-label={t("Xoá")}><Trash2 className="h-3.5 w-3.5" /></button>
                  </div>
                  {ann.note ? <p className="mt-2 whitespace-pre-wrap border-t border-line pt-2 text-xs leading-5 text-muted">{ann.note}</p> : null}
                </article>
              ))}
            </div>
          )}
        </div>
      </ReaderPanel>
    </>
  );
}
