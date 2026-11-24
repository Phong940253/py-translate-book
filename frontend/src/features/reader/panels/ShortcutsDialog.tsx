/** The keyboard map, on one screen. */
import { X } from "lucide-react";
import * as Dialog from "@radix-ui/react-dialog";
import { t } from "../../../lib/i18n";
import { READER_SHORTCUTS } from "./shortcutList";

export function ShortcutsDialog({
  shortcutsOpen,
  setShortcutsOpen,
}: {
  shortcutsOpen: boolean;
  setShortcutsOpen: (open: boolean) => void;
}) {
  return (
    <>
      <Dialog.Root open={shortcutsOpen} onOpenChange={setShortcutsOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-[130] bg-black/60 backdrop-blur-sm" />
          <Dialog.Content
            data-testid="reader-shortcuts"
            className="fixed left-1/2 top-1/2 z-[131] w-[calc(100vw-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-line bg-surface p-5 shadow-dialog outline-none"
          >
            <div className="mb-3 flex items-center justify-between">
              <Dialog.Title className="text-base font-semibold text-ink">{t("Phím tắt")}</Dialog.Title>
              <Dialog.Close asChild>
                <button type="button" className="focus-ring flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2" aria-label={t("Đóng")}>
                  <X className="h-4 w-4" />
                </button>
              </Dialog.Close>
            </div>
            <dl className="divide-y divide-line text-sm">
              {READER_SHORTCUTS.map((row) => (
                <div key={row.keys.join("")} className="flex items-center justify-between gap-3 py-2">
                  <dt className="flex gap-1">
                    {row.keys.map((key) => (
                      <kbd key={key} className="rounded-md border border-line bg-surface-2 px-2 py-0.5 font-mono text-xs text-ink">{key}</kbd>
                    ))}
                  </dt>
                  <dd className="text-right text-muted">{row.label}</dd>
                </div>
              ))}
            </dl>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
