/** The phone sheet: everything the 40px toolbar cannot hold. */
import { Bookmark, Headphones, Keyboard, ListTree, Maximize2, Minimize2, Search, Settings2, StickyNote, X } from "lucide-react";
import type { ReaderSettings } from "../settings";
import type { useReaderSearch } from "../hooks/useReaderSearch";
import * as Dialog from "@radix-ui/react-dialog";
import type { PanelName } from "./PanelName";
import { t } from "../../../lib/i18n";

export function MobileMenu({
  mobileMenuOpen,
  setMobileMenuOpen,
  setShortcutsOpen,
  openPanel,
  fullscreen,
  toggleFullscreen,
  settings,
  search,
  onBookmark,
}: {
  mobileMenuOpen: boolean;
  setMobileMenuOpen: (open: boolean) => void;
  setShortcutsOpen: (open: boolean) => void;
  openPanel: (panel: PanelName | null) => void;
  fullscreen: boolean;
  toggleFullscreen: () => void;
  settings: ReaderSettings;
  search: ReturnType<typeof useReaderSearch>;
  onBookmark: () => void;
}) {
  return (
    <>
      <Dialog.Root open={mobileMenuOpen} onOpenChange={setMobileMenuOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-[120] bg-black/60 backdrop-blur-sm sm:hidden" />
          <Dialog.Content
            data-testid="reader-menu"
            className="fixed inset-x-0 bottom-0 z-[121] max-h-[85dvh] overflow-y-auto rounded-t-2xl border-t border-line bg-surface p-4 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-dialog outline-none sm:hidden"
          >
            <div className="mb-2 flex items-center justify-between">
              <Dialog.Title className="text-sm font-bold text-ink">{t("Công cụ")}</Dialog.Title>
              <Dialog.Close asChild>
                <button type="button" className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2" aria-label={t("Đóng")}>
                  <X className="h-5 w-5" />
                </button>
              </Dialog.Close>
            </div>
            <div className="divide-y divide-line overflow-hidden rounded-xl border border-line">
              {[
                { label: t("Đọc aloud / TTS"), icon: Headphones, onClick: () => openPanel("tts") },
                { label: t("Tìm trong sách"), icon: Search, onClick: () => openPanel("search") },
                { label: t("Mục lục"), icon: ListTree, onClick: () => openPanel("toc") },
                { label: t("Ghim trang này"), icon: Bookmark, onClick: onBookmark },
                { label: t("Ghi chú & đánh dấu"), icon: StickyNote, onClick: () => openPanel("annotations") },
                { label: t("Cài đặt đọc"), icon: Settings2, onClick: () => openPanel("settings") },
                {
                  label: fullscreen ? t("Thoát toàn màn hình") : t("Toàn màn hình"),
                  icon: fullscreen ? Minimize2 : Maximize2,
                  onClick: () => void toggleFullscreen(),
                },
                { label: t("Phím tắt"), icon: Keyboard, onClick: () => setShortcutsOpen(true) },
              ].map((item) => (
                <Dialog.Close asChild key={item.label}>
                  <button
                    type="button"
                    className="focus-ring flex min-h-12 w-full items-center gap-3 px-3 text-left text-sm text-ink hover:bg-surface-2"
                    onClick={item.onClick}
                  >
                    <item.icon className="h-4 w-4 shrink-0 text-muted" /> {item.label}
                  </button>
                </Dialog.Close>
              ))}
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
