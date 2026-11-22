/** A book footnote, in the same sheet shape the reader panels use. */
import { StickyNote, X } from "lucide-react";
import { ReaderPanel } from "../ReaderPanel";
import * as Dialog from "@radix-ui/react-dialog";
import { t } from "../../../lib/i18n";

export function FootnoteSheet({
  footnote,
  closeFootnote,
}: {
  footnote: { text: string; id: string } | null;
  closeFootnote: () => void;
}) {
  return (
    <>
      {/* Footnote popup (same affordance as the v1 reader) */}
      <ReaderPanel
        open={Boolean(footnote)}
        onOpenChange={(open) => { if (!open) closeFootnote(); }}
        contentClassName="fixed inset-x-0 bottom-0 z-[70] max-h-[70dvh] overflow-y-auto rounded-t-2xl border border-line bg-surface p-5 pb-[calc(1.25rem+env(safe-area-inset-bottom))] shadow-dialog outline-none sm:bottom-auto sm:left-1/2 sm:top-1/2 sm:w-[min(92vw,36rem)] sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-2xl sm:pb-5"
        overlayClassName="fixed inset-0 z-[70] bg-black/45 backdrop-blur-sm"
        motion="bottom"
        drag
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <Dialog.Title className="flex items-center gap-2 text-base font-semibold text-ink">
              <StickyNote className="h-4 w-4 text-accent" /> Chú thích
            </Dialog.Title>
            <Dialog.Description className="mt-0.5 text-xs text-muted">Nội dung chú thích trong sách · #{footnote?.id}</Dialog.Description>
          </div>
          <Dialog.Close asChild>
            <button className="focus-ring flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng chú thích")}><X className="h-4 w-4" /></button>
          </Dialog.Close>
        </div>
        <p className="mt-4 whitespace-pre-line text-sm leading-7 text-ink">{footnote?.text || "Không có nội dung chú thích."}</p>
      </ReaderPanel>
    </>
  );
}
