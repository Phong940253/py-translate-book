/** Dictionary / translation of the selected passage. */
import { Bot, Loader2, X } from "lucide-react";
import type { UseMutationResult } from "@tanstack/react-query";
import type { Selection } from "../readerDom";
import { ReaderPanel } from "../ReaderPanel";
import * as Dialog from "@radix-ui/react-dialog";
import { t } from "../../../lib/i18n";

type LookupPayload = { engine?: string; result?: string; error?: string; cached?: boolean };

export function LookupDialog({
  lookupOpen,
  setLookupOpen,
  selection,
  lookup,
}: {
  lookupOpen: boolean;
  setLookupOpen: (open: boolean) => void;
  selection: Selection | null;
  lookup: UseMutationResult<LookupPayload, Error, Selection & { refresh?: boolean }>;
}) {
  return (
    <>
      {/* Lookup */}
      <ReaderPanel
        open={lookupOpen}
        onOpenChange={setLookupOpen}
        contentClassName="fixed left-1/2 top-1/2 z-50 w-[calc(100vw-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-line bg-surface p-5 shadow-dialog outline-none"
        overlayClassName="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm"
        motion="center"
      >
        <div className="flex items-start justify-between gap-3">
          <div><Dialog.Title className="flex items-center gap-2 text-base font-semibold text-ink"><Bot className="h-4 w-4 text-accent" /> {t("Giải thích")}</Dialog.Title><Dialog.Description className="mt-1 line-clamp-2 text-xs text-muted">{selection?.quote}</Dialog.Description></div>
          <Dialog.Close asChild><button className="flex h-8 w-8 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng")}><X className="h-4 w-4" /></button></Dialog.Close>
        </div>
        <div className="mt-4">
          {lookup.isPending ? <p className="flex items-center gap-2 text-sm text-muted"><Loader2 className="h-4 w-4 animate-spin text-accent" /> {t("Đang hỏi AI…")}</p> : lookup.isError ? <p className="text-sm text-danger">{lookup.error instanceof Error ? lookup.error.message : "Không tra được."}</p> : <p className="whitespace-pre-wrap text-sm leading-6 text-ink">{lookup.data?.result || "Không có kết quả."}</p>}
          {lookup.data?.engine ? (
            <p className="mt-3 flex items-center gap-2 text-xs text-faint">
              Provider: {lookup.data.engine}
              {lookup.data.cached ? <span>{t("· đã trả lời trước đó")}</span> : null}
              {selection ? (
                <button
                  type="button"
                  className="focus-ring ml-auto rounded-lg px-2 py-1 text-muted hover:bg-surface-2 hover:text-ink"
                  onClick={() => lookup.mutate({ ...selection, refresh: true })}
                  disabled={lookup.isPending}
                >
                  {t("Tra lại")}
                </button>
              ) : null}
            </p>
          ) : null}
        </div>
      </ReaderPanel>
    </>
  );
}
