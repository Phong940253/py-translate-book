/** The reader's two top bars: the desktop toolbar and the phone strip.
 *
 *  Kept out of `ReaderPage` because it is markup only — every value it shows is
 *  passed in, so it can be moved (or read) without dragging the reader's state
 *  with it. The percent labels and the two 2 px bars are painted through refs by
 *  the scroll handler: re-rendering the page on every scroll frame would remount
 *  the chapter iframe.
 */
import {
  ArrowLeft,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Ellipsis,
  Headphones,
  Keyboard,
  Maximize2,
  Minimize2,
  Search,
  Settings2,
  StickyNote,
} from "lucide-react";
import type { RefObject } from "react";
import { cn } from "../../../lib/cn";
import { t } from "../../../lib/i18n";

const iconButton =
  "focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink";

export function ReaderHeader({
  bookTitle,
  chapterLabel,
  chapter,
  total,
  ttsActive,
  fullscreen,
  progressRef,
  percentRef,
  progressMobileRef,
  percentMobileRef,
  onBack,
  onPrev,
  onNext,
  onToc,
  onSearch,
  onTts,
  onAnnotations,
  onSettings,
  onFullscreen,
  onShortcuts,
  onMenu,
}: {
  bookTitle: string;
  chapterLabel: string;
  chapter: number;
  total: number;
  ttsActive: boolean;
  fullscreen: boolean;
  progressRef: RefObject<HTMLDivElement | null>;
  percentRef: RefObject<HTMLSpanElement | null>;
  progressMobileRef: RefObject<HTMLDivElement | null>;
  percentMobileRef: RefObject<HTMLSpanElement | null>;
  onBack: () => void;
  onPrev: () => void;
  onNext: () => void;
  onToc: () => void;
  onSearch: () => void;
  onTts: () => void;
  onAnnotations: () => void;
  onSettings: () => void;
  onFullscreen: () => void;
  onShortcuts: () => void;
  onMenu: () => void;
}) {
  return (
    <>
      <header className="relative z-[100] flex h-14 shrink-0 items-center gap-1 border-b border-line bg-surface/95 px-2 backdrop-blur sm:gap-2 sm:px-4">
        <button
          className="focus-ring flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink"
          onClick={onBack}
          aria-label={t("Về thư viện")}
        >
          <ArrowLeft className="h-5 w-5" />
        </button>
        {/* The title block *is* the table of contents button: the line you read
            is the thing you click, so the header carries one icon less. */}
        <button
          type="button"
          className="focus-ring group hidden min-w-0 flex-1 items-center gap-1.5 rounded-xl px-1.5 py-1 text-left hover:bg-surface-2 sm:flex"
          onClick={onToc}
          aria-label={t("Mục lục")}
          title={t("Mục lục")}
        >
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-semibold text-ink">{bookTitle}</span>
            <span className="block truncate text-xs text-muted">
              {chapterLabel} · {chapter}/{total} ·{" "}
              <span ref={percentRef} className="tabular-nums">0%</span>
            </span>
          </span>
          <ChevronDown className="h-4 w-4 shrink-0 text-faint transition-colors group-hover:text-muted" />
        </button>
        {/* The phone strip below carries the chapter title and opens the toc, so
            this bar keeps the book title as plain text. */}
        <div className="min-w-0 flex-1 truncate text-sm font-semibold text-ink sm:hidden">{bookTitle}</div>
        <div className="flex shrink-0 items-center gap-0.5">
          <button className={cn(iconButton, "hidden sm:flex disabled:opacity-35")} onClick={onPrev} disabled={chapter <= 1} aria-label={t("Chương trước")}>
            <ChevronLeft className="h-5 w-5" />
          </button>
          <button className={cn(iconButton, "hidden sm:flex disabled:opacity-35")} onClick={onNext} disabled={chapter >= total} aria-label={t("Chương sau")}>
            <ChevronRight className="h-5 w-5" />
          </button>
          <button className={cn(iconButton, "hidden sm:flex")} onClick={onSearch} aria-label={t("Tìm trong sách")} title={t("Tìm trong sách")}>
            <Search className="h-5 w-5" />
          </button>
          <button
            className={cn(iconButton, ttsActive ? "bg-accent-soft text-accent" : "text-muted")}
            onClick={onTts}
            aria-label={t("Đọc aloud / TTS")}
            title={t("Đọc aloud / TTS")}
          >
            <Headphones className="h-5 w-5" />
          </button>
          <button className={cn(iconButton, "hidden sm:flex")} onClick={onAnnotations} aria-label={t("Ghi chú & đánh dấu")} title={t("Ghi chú & đánh dấu")}>
            <StickyNote className="h-5 w-5" />
          </button>
          <button className={iconButton} onClick={onSettings} aria-label={t("Cài đặt đọc")} title={t("Cài đặt đọc")}>
            <Settings2 className="h-5 w-5" />
          </button>
          <button
            className={cn(iconButton, "hidden sm:flex")}
            onClick={onFullscreen}
            aria-label={fullscreen ? t("Thoát toàn màn hình") : t("Toàn màn hình")}
            title={fullscreen ? t("Thoát toàn màn hình") : t("Toàn màn hình")}
          >
            {fullscreen ? <Minimize2 className="h-5 w-5" /> : <Maximize2 className="h-5 w-5" />}
          </button>
          <button className={cn(iconButton, "hidden sm:flex")} onClick={onShortcuts} aria-label={t("Phím tắt")} title={t("Phím tắt (?)")}>
            <Keyboard className="h-5 w-5" />
          </button>
        </div>
        {/* Where the reader is in the book: the chapter share plus the place
            inside it, painted from the scroll handler (no re-render). Hidden on
            phones, where the chapter bar right below carries the same line —
            two identical bars stacked read as two different progress values. */}
        <div className="absolute inset-x-0 bottom-0 hidden h-[2px] overflow-hidden sm:block" aria-hidden="true" data-testid="reader-progress-header">
          <div ref={progressRef} className="h-full origin-left bg-accent transition-transform duration-150" style={{ transform: "scaleX(0)" }} />
        </div>
      </header>

      <div className="relative z-[100] flex h-12 shrink-0 items-center gap-1 border-b border-line bg-surface/95 px-2 sm:hidden">
        <button
          className="focus-ring flex h-10 w-10 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink disabled:opacity-35"
          onClick={onPrev}
          disabled={chapter <= 1}
          aria-label={t("Chương trước")}
        >
          <ChevronLeft className="h-5 w-5" />
        </button>
        <button
          type="button"
          className="focus-ring flex h-10 min-w-0 flex-1 items-center justify-center truncate rounded-lg px-1 text-center text-xs text-muted hover:bg-surface-2 hover:text-ink"
          onClick={onToc}
          aria-label={t("Mục lục")}
          title={t("Mục lục")}
        >
          {chapterLabel} · {chapter}/{total} ·{" "}
          <span ref={percentMobileRef} className="tabular-nums">0%</span>
        </button>
        <button
          className="focus-ring flex h-10 w-10 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink disabled:opacity-35"
          onClick={onNext}
          disabled={chapter >= total}
          aria-label={t("Chương sau")}
        >
          <ChevronRight className="h-5 w-5" />
        </button>
        <button
          className="focus-ring flex h-10 w-10 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink"
          onClick={onMenu}
          aria-label={t("Công cụ")}
          data-testid="reader-more"
        >
          <Ellipsis className="h-5 w-5" />
        </button>
        <div className="absolute inset-x-0 bottom-0 h-[2px] overflow-hidden" aria-hidden="true" data-testid="reader-progress-chapter">
          <div ref={progressMobileRef} className="h-full origin-left bg-accent transition-transform duration-150" style={{ transform: "scaleX(0)" }} />
        </div>
      </div>
    </>
  );
}
