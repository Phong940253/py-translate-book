import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { Link, useSearchParams } from "react-router-dom";
import { LibraryCardSkeleton, Skeleton } from "../../components/Skeleton";
import { apiUrl } from "../../lib/apiBase.mjs";
import * as Dialog from "@radix-ui/react-dialog";
import {
  BookOpen,
  CalendarDays,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  Download,
  Ellipsis,
  Eye,
  FolderPlus,
  HardDriveDownload,
  WifiOff,
  Headphones,
  Languages,
  LibraryBig,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Search,
  Square,
  X,
} from "lucide-react";
import {
  formatBytes,
  createCollection,
  deleteCollection,
  getCollections,
  getContinueReading,
  getLibraryBook,
  getLibraryItems,
  getLibraryStatus,
  previewBook,
  scanLibrary,
  setCollectionBooks,
  type LibraryCard,
  type LibraryEntry,
} from "../../lib/api";
import { copy } from "../../lib/copy";
import { cn } from "../../lib/cn";
import { useReducedMotionPref } from "../../lib/motion";
import { DURATION, EASE, DISTANCE, STAGGER, STAGGER_MAX_ITEMS } from "../../lib/motionTokens";
import {
  cancelOfflineDownload,
  downloadBook,
  removeOfflineBook,
  useOfflineBooks,
  useOfflineProgress,
} from "../../lib/offline";
import { t } from "../../lib/i18n";
import { confirmAction, promptText } from "../../lib/dialog";
import { readerHrefFor } from "../../lib/lastBook";
import { useToast, errorMessage } from "../../lib/toast";
import { useLibraryQuery, type LibrarySort } from "./useLibraryQuery";
import { BookDrawer } from "./BookDrawer";
import { ContentSearch } from "./ContentSearch";

const PAGE_SIZE = 24;
// A phone shows one card per row, so 24 cards is ~5 600 px of scrolling before
// the pager. Twelve keeps the same page in reach without changing the desktop
// grid at all.
const PAGE_SIZE_PHONE = 12;

function usePhoneLayout() {
  const [phone, setPhone] = useState(() => window.matchMedia("(max-width: 639px)").matches);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 639px)");
    const onChange = () => setPhone(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);
  return phone;
}

const statusStyle: Record<string, string> = {
  done: "bg-ok/12 text-ok border-ok/25",
  partial: "bg-warning/12 text-warning border-warning/25",
  assumed: "bg-info/12 text-info border-info/25",
  untranslated: "bg-surface-2 text-muted border-line",
};

const statusLabel: Record<string, string> = {
  done: t("Đã dịch"),
  partial: t("Đang dịch"),
  assumed: t("Bản dịch cũ"),
  untranslated: t("Bản gốc"),
};

const sortOptions: Array<{ id: LibrarySort; label: string }> = [
  { id: "added", label: t("Ngày thêm") },
  { id: "name", label: t("Tên") },
  { id: "chapters", label: t("Số chương") },
  { id: "edited", label: t("Sửa lần cuối") },
  { id: "read", label: t("Đọc gần đây") },
];

function coverUrl(entry: LibraryEntry | null) {
  return entry ? coverForPath(entry.path) : "";
}

function coverForPath(path: string) {
  return apiUrl(`/api/books/cover?path=${encodeURIComponent(path)}`);
}

function formatFileDate(timestamp: number | null | undefined) {
  if (!timestamp) return t("Không rõ ngày");
  return new Intl.DateTimeFormat("vi-VN", { dateStyle: "medium", timeStyle: "short" }).format(timestamp * 1000);
}

type PreviewState = { path: string; name: string; title: string; chapter: number };

export function LibraryPage() {
  const reduce = useReducedMotionPref();
  const [preview, setPreview] = useState<PreviewState | null>(null);

  const lib = useLibraryQuery({ preview });
  const {
    query, status, sort, page, collection, update, searchDraft, setSearchDraft,
    library, continueShelf, collections, scanStatus, previewQuery, itemsParams,
  } = lib;

  const [manageOpen, setManageOpen] = useState(false);
  const [drawerCard, setDrawerCard] = useState<LibraryCard | null>(null);
  const [showContentSearch, setShowContentSearch] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [menuFor, setMenuFor] = useState<{ card: LibraryCard; path: string } | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [scanBusy, setScanBusy] = useState(false);
  const queryClient = useQueryClient();
  const toast = useToast();
  const offlineBooks = useOfflineBooks();
  const offlineProgress = useOfflineProgress();
  const offlineTotal = useMemo(
    () => offlineBooks.reduce((sum, book) => sum + book.bytes, 0),
    [offlineBooks],
  );

  const phone = usePhoneLayout();
  const cards = library.data?.items ?? [];
  const facets = library.data?.facets;
  const showShelf = !query && status === "all" && page === 1 && !collection;

  const filters = [
    { id: "all", label: t("Tất cả"), count: facets?.all ?? 0 },
    { id: "done", label: t("Đã dịch"), count: facets?.done ?? 0 },
    { id: "partial", label: t("Đang dịch"), count: facets?.partial ?? 0 },
    { id: "assumed", label: t("Bản dịch cũ"), count: facets?.assumed ?? 0 },
    { id: "untranslated", label: t("Bản gốc"), count: facets?.untranslated ?? 0 },
  ];

  /**
   * The file a card acts on. An explicit pick in the version <select> always
   * wins; with no pick we continue in the file the reader actually stopped in
   * (falling back to the preferred translation). Everything the card shows —
   * "Đọc tiếp chương N", the link target, "Đọc tới chương N" — comes from this
   * entry, never from the card-wide `read` summary, which belongs to whichever
   * variant happened to be read last.
   */
  const chosen = (card: LibraryCard, versions: Record<string, string>): LibraryEntry | null => {
    const picked = (card.entries ?? []).find((item) => item.path === versions[card.book_id]);
    if (picked) return picked;
    const started = (card.entries ?? [])
      .filter((item) => (item.read?.chapter ?? 0) > 1)
      .sort((a, b) => (b.read?.at || 0) - (a.read?.at || 0))[0];
    return started ?? card.preferred ?? (card.entries ?? [])[0] ?? null;
  };

  const [versions, setVersions] = useState<Record<string, string>>({});

  const openPreview = (card: LibraryCard, entry: LibraryEntry) => {
    setPreview({ path: entry.path, name: entry.name, title: card.title, chapter: 1 });
  };

  const startOffline = (path: string, name: string, refresh = false) => {
    void downloadBook(path, name, { refresh }).then((result) => {
      if (!result.ok && !result.cancelled && result.error !== "already-downloading") {
        toast.error(copy.offline.failed);
      }
    });
  };

  const refreshLibrary = async () => {
    setScanBusy(true);
    try {
      await scanLibrary();
      toast.info(t("Đang quét lại thư viện…"));
      window.setTimeout(() => {
        void queryClient.invalidateQueries({ queryKey: ["library-items"] });
        void queryClient.invalidateQueries({ queryKey: ["library-status"] });
      }, 800);
    } catch (error) {
      toast.error(errorMessage(error, t("Không thể làm mới thư viện.")));
    } finally {
      setScanBusy(false);
    }
  };

  const toggleSelected = (bookId: string) => {
    setSelected((prev) => (prev.includes(bookId) ? prev.filter((id) => id !== bookId) : [...prev, bookId]));
  };

  const addToCollection = async (collectionId: number) => {
    try {
      const result = await setCollectionBooks(collectionId, selected, true);
      toast.success(t("Đã thêm {n} sách vào bộ sưu tập", { n: result.changed }));
      setSelected([]);
      setSelecting(false);
      void queryClient.invalidateQueries({ queryKey: ["library-collections"] });
    } catch (error) {
      toast.error(errorMessage(error, t("Không thêm được vào bộ sưu tập.")));
    }
  };

  const newCollection = async () => {
    const name = await promptText({
      title: t("Bộ sưu tập mới"),
      label: t("Tên bộ sưu tập"),
      placeholder: t("Ví dụ: Đang đọc dở"),
      confirmLabel: t("Tạo"),
    });
    if (!name) return;
    try {
      const created = await createCollection(name.trim());
      toast.success(t("Đã tạo bộ sưu tập “{name}”", { name: created.collection.name }));
      void queryClient.invalidateQueries({ queryKey: ["library-collections"] });
      update({ collection: created.collection.id, page: 1 });
    } catch (error) {
      toast.error(errorMessage(error, t("Không tạo được bộ sưu tập.")));
    }
  };

  const removeCollection = async (collectionId: number) => {
    const ok = await confirmAction({
      title: t("Xoá bộ sưu tập này?"),
      description: t("Sách vẫn còn trong thư viện, chỉ mất nhóm đã tạo."),
      confirmLabel: t("Xoá"),
      danger: true,
    });
    if (!ok) return;
    try {
      await deleteCollection(collectionId);
      update({ collection: null, page: 1 });
      void queryClient.invalidateQueries({ queryKey: ["library-collections"] });
      toast.success(t("Đã xoá bộ sưu tập"));
    } catch (error) {
      toast.error(errorMessage(error, t("Không xoá được bộ sưu tập.")));
    }
  };

  const openDrawer = (card: LibraryCard) => {
    setDrawerCard(card);
    // The drawer needs the chapter list; warm it while the sheet slides in.
    void queryClient.prefetchQuery({
      queryKey: ["library-book", card.book_id],
      queryFn: () => getLibraryBook(card.book_id),
    });
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="label">EPUB library</p>
          <h1 className="page-title mt-2">{copy.library.title}</h1>
          <p className="mt-2 text-sm leading-6 text-muted">{copy.library.subtitle}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link to="/jobs/new" className="btn btn-primary">
            <Plus className="h-4 w-4" /> {t("Dịch sách mới")}
          </Link>
          <button type="button" className="btn btn-secondary shrink-0" onClick={() => setManageOpen(true)}>
            <HardDriveDownload className="h-4 w-4" />
            {copy.offline.manage}
            {offlineBooks.length ? (
              <span className="ml-0.5 rounded-full bg-accent-soft px-1.5 py-0.5 text-xs font-semibold text-accent">
                {offlineBooks.length}
              </span>
            ) : null}
          </button>
          <button
            className="btn btn-secondary shrink-0"
            onClick={() => void refreshLibrary()}
            disabled={scanBusy || scanStatus.data?.scanning}
            title={t("Quét lại thư mục để thấy sách mới")}
          >
            <RefreshCw className={cn("h-4 w-4", (scanBusy || scanStatus.data?.scanning) && "animate-spin")} />
            {copy.library.refresh}
          </button>
        </div>
      </div>

      {showShelf && continueShelf.isLoading ? (
        // The shelf is 126px tall and arrives after the first paint; without a
        // placeholder it pushed the search card — and the grid below it — down
        // by exactly that much (0.10 CLS on a phone).
        <section className="h-[126px] space-y-2" aria-hidden data-testid="continue-shelf-skeleton">
          <Skeleton className="h-4 w-24" />
          <div className="flex gap-3 overflow-hidden">
            {Array.from({ length: 4 }).map((_, index) => <Skeleton key={index} className="h-[98px] w-56 shrink-0 rounded-xl" />)}
          </div>
        </section>
      ) : showShelf && continueShelf.data?.items?.length ? (
        <section className="space-y-2" data-testid="continue-shelf">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-faint">{t("Tiếp tục đọc")}</h2>
          <div className="flex gap-3 overflow-x-auto pb-1">
            {(continueShelf.data.items ?? []).map((card) => {
              const entry = card.preferred ?? card.source ?? null;
              const reading = card.read!;
              return (
                <Link
                  key={card.book_id}
                  to={`/read?path=${encodeURIComponent(reading.path || entry?.path || "")}${reading.chapter > 1 ? `&n=${reading.chapter}` : ""}`}
                  className="w-56 shrink-0 rounded-xl border border-line bg-surface-2/60 p-3 transition hover:border-accent/50 hover:bg-surface-2"
                >
                  <p className="line-clamp-2 text-xs font-medium leading-5 text-ink">{card.title || card.base_name}</p>
                  <p className="mt-1 text-xs text-muted">
                    {t("Chương {n}", { n: reading.chapter })}
                    {reading.pct ? ` · ${reading.pct}%` : ""}
                  </p>
                  <div className="mt-2 h-1 overflow-hidden rounded-full bg-surface-3">
                    <div className="h-full rounded-full bg-accent" style={{ width: `${Math.max(2, Math.min(100, reading.pct))}%` }} />
                  </div>
                </Link>
              );
            })}
          </div>
        </section>
      ) : showShelf ? (
        // Same box as the placeholder: dropping it for a reader with nothing in
        // progress pulled the whole page up by the shelf's height (0.10 CLS).
        <section className="h-[126px] space-y-2" data-testid="continue-shelf-empty">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-faint">{t("Tiếp tục đọc")}</h2>
          <p className="flex h-[98px] items-center justify-center rounded-xl border border-dashed border-line px-4 text-center text-xs text-muted">
            {t("Sách bạn đang đọc sẽ hiện ở đây.")}
          </p>
        </section>
      ) : null}

      <div className="card space-y-3 p-4">
        {/* Searching names and searching text are two different questions, so
            they are two modes of one box rather than a button that silently
            starts parsing every EPUB in the library. */}
        <div className="flex gap-1 rounded-xl bg-surface-2 p-1 sm:w-max" role="tablist" aria-label={t("Phạm vi tìm kiếm")}>
          {[
            { id: "names", label: t("Tên sách") },
            { id: "content", label: t("Trong nội dung") },
          ].map((item) => {
            const active = item.id === "content" ? showContentSearch : !showContentSearch;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={active}
                data-testid={`search-mode-${item.id}`}
                onClick={() => setShowContentSearch(item.id === "content")}
                className={cn(
                  "focus-ring relative min-h-9 flex-1 rounded-lg px-3 text-xs font-medium sm:flex-none",
                  active ? "text-ink" : "text-muted hover:text-ink",
                )}
              >
                {/* The pill slides between the tabs instead of jumping: the two
                    modes are one control, and the eye should follow the choice. */}
                {active ? (
                  <m.span
                    layoutId="library-search-mode"
                    aria-hidden
                    className="absolute inset-0 rounded-lg bg-surface shadow-sm"
                    transition={{ duration: reduce ? 0 : DURATION.base, ease: EASE }}
                  />
                ) : null}
                <span className="relative">{item.label}</span>
              </button>
            );
          })}
        </div>
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
            <input
              className="input pl-9"
              type="search"
              placeholder={copy.library.search}
              value={searchDraft}
              onChange={(event) => setSearchDraft(event.target.value)}
            />
          </div>
          <label className="flex items-center gap-2 text-xs text-muted">
            <span className="shrink-0">{t("Sắp xếp")}</span>
            <select
              className="input min-h-9 py-1 text-xs"
              value={sort}
              onChange={(event) => update({ sort: event.target.value, page: 1 })}
            >
              {sortOptions.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                  {option.id === "added" ? " " + t("mới nhất trước") : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 text-xs text-muted">
            <span className="shrink-0">{t("Bộ sưu tập")}</span>
            <select
              className="input min-h-9 py-1 text-xs"
              value={collection ?? ""}
              onChange={(event) => update({ collection: event.target.value || null, page: 1 })}
            >
              <option value="">{t("Tất cả sách")}</option>
              {(collections.data?.collections ?? []).map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} ({item.count})
                </option>
              ))}
            </select>
          </label>
          <div className="flex gap-1">
            <button type="button" className="btn btn-ghost min-h-9 px-2 text-xs" onClick={() => void newCollection()} title={t("Bộ sưu tập mới")}>
              <FolderPlus className="h-4 w-4" />
            </button>
            {collection ? (
              <button
                type="button"
                className="btn btn-ghost min-h-9 px-2 text-xs text-danger"
                onClick={() => void removeCollection(Number(collection))}
                title={t("Xoá bộ sưu tập")}
              >
                <X className="h-4 w-4" />
              </button>
            ) : null}
          </div>
        </div>
        {/* One scrolling row, never wrapping: the counts arrive with the
            library request, and a chip that grows by a digit used to push the
            whole grid down a row on a phone (0.10 CLS). On a phone it also
            sticks under the 56 px header, because the grid below it is ~6 000 px
            long and filtering at the top only would mean scrolling back. */}
        <div className="sticky top-14 z-10 -mx-1 flex items-center gap-2 overflow-x-auto bg-surface px-1 py-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden md:static md:bg-transparent md:py-0">
          {filters.map((item) => (
            <button
              key={item.id}
              type="button"
              className={cn(
                "shrink-0 rounded-full border px-3 py-1.5 text-xs font-medium transition",
                status === item.id
                  ? "border-accent bg-accent-soft text-accent"
                  : "border-line bg-surface-2 text-muted hover:border-line-strong hover:text-ink",
              )}
              onClick={() => update({ status: item.id, page: 1 })}
              aria-pressed={status === item.id}
            >
              {item.label}
              <span className="ml-1.5 text-xs tabular-nums opacity-70">{item.count}</span>
            </button>
          ))}
          <span className="mx-1 h-4 w-px bg-line" />
          <button
            type="button"
            className={cn(
              "rounded-full border px-3 py-1.5 text-xs font-medium transition",
              selecting ? "border-accent bg-accent-soft text-accent" : "border-line bg-surface-2 text-muted hover:text-ink",
            )}
            onClick={() => {
              setSelecting(!selecting);
              setSelected([]);
            }}
            aria-pressed={selecting}
          >
            <CheckSquare className="mr-1 inline h-3.5 w-3.5" /> {t("Chọn nhiều")}
          </button>
        </div>
      </div>

      {showContentSearch ? (
        <ContentSearch query={query} onClose={() => setShowContentSearch(false)} />
      ) : null}

      {selecting ? (
        <div className="sticky top-2 z-30 flex flex-wrap items-center gap-2 rounded-xl border border-accent/40 bg-surface-3/95 p-3 shadow-lg backdrop-blur">
          <span className="text-xs font-medium text-ink">{t("Đã chọn {n} sách", { n: selected.length })}</span>
          <select
            className="input min-h-8 max-w-52 py-1 text-xs"
            data-testid="bulk-collection"
            value=""
            disabled={!selected.length}
            onChange={(event) => {
              if (event.target.value) void addToCollection(Number(event.target.value));
            }}
          >
            <option value="">{t("Thêm vào bộ sưu tập…")}</option>
            {(collections.data?.collections ?? []).map((item) => (
              <option key={item.id} value={item.id}>{item.name}</option>
            ))}
          </select>
          <button type="button" className="btn btn-ghost min-h-8 px-2 text-xs" onClick={() => setSelected([])}>
            {t("Bỏ chọn")}
          </button>
          <span className="ml-auto text-xs text-faint">
            {t("Bulk dịch / pre-cache để sau: mỗi bản dịch chiếm nhiều RAM.")}
          </span>
        </div>
      ) : null}

      {library.data?.indexing || (scanStatus.data?.scanning && !cards.length) ? (
        <div className="animate-fade-in space-y-4" data-testid="library-indexing">
          <div className="card flex items-center gap-3 p-4 text-sm text-muted">
            <Loader2 className="h-4 w-4 animate-spin text-accent" />
            {t("Đang lập chỉ mục thư viện lần đầu… danh sách sẽ tự hiện ra.")}
          </div>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {Array.from({ length: 6 }).map((_, index) => <LibraryCardSkeleton key={index} />)}
          </div>
        </div>
      ) : library.isLoading ? (
        // The skeleton occupies the grid's final height, so the first paint and
        // the loaded grid are the same layout (CLS 0.23 → 0 on this route).
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" data-testid="library-skeleton">
          {Array.from({ length: 6 }).map((_, index) => <LibraryCardSkeleton key={index} />)}
        </div>
      ) : library.isError ? (
        offlineBooks.length ? (
          /* The server is unreachable (on a phone: no Wi-Fi). The downloaded
             books are still readable, so show them instead of an error: without
             this the library was an empty grid and there was no way at all to
             open a book offline. */
          <div className="space-y-3">
            <div className="card flex flex-wrap items-center gap-3 p-4 text-sm text-muted">
              <WifiOff className="h-4 w-4 shrink-0 text-accent" />
              <span className="flex-1">{copy.offline.offlineHint}</span>
            </div>
            <p className="text-sm font-medium text-ink">{copy.offline.shelfTitle}</p>
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" data-testid="offline-shelf">
              {offlineBooks.map((book) => (
                <article key={book.path} className="card overflow-hidden">
                  <div className="flex items-start gap-3 p-4">
                    <img
                      src={coverForPath(book.path)}
                      alt=""
                      loading="lazy"
                      className="h-24 w-[68px] shrink-0 rounded-lg border border-line object-cover"
                      onError={(event) => { event.currentTarget.style.visibility = "hidden"; }}
                    />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium text-ink">{book.name}</p>
                      <p className="mt-1 text-xs text-faint">{formatBytes(book.bytes)}</p>
                      <Link
                        to={readerHrefFor(book.path)}
                        className="focus-ring mt-3 inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white"
                      >
                        <BookOpen className="h-3.5 w-3.5" /> {copy.offline.read}
                      </Link>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          </div>
        ) : (
          <div className="card p-8 text-sm text-danger">
            {library.error instanceof Error ? library.error.message : t("Không tải được thư viện.")}
          </div>
        )
      ) : !cards.length ? (
        <div className="card animate-fade-in p-10 text-center">
          <LibraryBig className="mx-auto h-10 w-10 text-faint" />
          <p className="mt-3 text-sm text-muted">{query || status !== "all" ? t("Không có sách nào khớp bộ lọc.") : copy.library.empty}</p>
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {cards.map((card, index) => {
            const entry = chosen(card, versions);
            const cardStatus = entry?.status ?? "untranslated";
            const dl = entry ? offlineProgress[entry.path] : undefined;
            const saved = entry ? offlineBooks.find((book) => book.path === entry.path) : undefined;
            const resumeTarget = card.source
              ? (card.translations ?? [])
                .filter((item) => (item.progress?.chapter || 0) > 0 && item.status !== "done")
                .sort((a, b) => (b.progress?.chapter || 0) - (a.progress?.chapter || 0))[0]
              : undefined;
            const isSelected = selected.includes(card.book_id);
            // One row, at most two pills plus "+N": the card's pill row used to
            // wrap to a second line for books with audio and a duplicate, which
            // made every card in the grid a different height.
            const pills: { key: string; content: ReactNode; className: string; title: string }[] = [
              entry?.chapters
                ? { key: "chapters", content: <>{entry.chapters} {t("chương")}</>, className: "bg-surface-3/70 text-faint", title: `${entry.chapters} ${t("chương")}` }
                : null,
              card.audio.chapters
                ? { key: "audio", content: <><Headphones className="h-3 w-3" /> {card.audio.chapters}</>, className: "bg-ok/10 text-ok", title: formatBytes(card.audio.bytes) }
                : null,
              card.duplicate
                ? { key: "duplicate", content: t("Trùng"), className: "border border-warning/25 bg-warning/10 text-warning", title: t("Có file khác cùng nội dung") }
                : null,
            ].filter((pill) => pill !== null);
            return (
              <m.article
                key={card.book_id}
                data-testid="library-card"
                initial={reduce ? { opacity: 0 } : { opacity: 0, y: DISTANCE.nudge }}
                animate={{ opacity: 1, y: 0 }}
                transition={{
                  duration: reduce ? 0 : DURATION.base,
                  ease: EASE,
                  // A 24-card page staggers for 264 ms in total; a longer page
                  // would make the last card look late, so the delay is capped.
                  delay: reduce ? 0 : Math.min(index, STAGGER_MAX_ITEMS - 1) * STAGGER,
                }}
                className={cn(
                  "group relative flex h-full min-w-0 flex-col overflow-hidden rounded-2xl border bg-gradient-to-br from-surface via-surface to-surface-2/60 shadow-card transition duration-200 hover:-translate-y-0.5 hover:shadow-float",
                  isSelected ? "border-accent/70 ring-1 ring-accent/40" : "border-line hover:border-accent/40",
                )}
              >
                {/* One card is: cover 96×144, title (always two lines), one pill
                    row, one meta row, footer. The file name and the version
                    <select> used to sit here too — nine elements in a 224 px
                    column — and both are already one tap away in the card menu
                    ("Phiên bản") or the drawer. A fixed height everywhere means
                    the skeleton and the loaded grid do not resize. */}
                <div className="flex min-w-0 gap-4 p-4 pb-3">
                  <button
                    type="button"
                    className="relative h-36 w-24 shrink-0 overflow-hidden rounded-xl border border-line-strong bg-gradient-to-br from-accent-soft via-surface-3 to-surface-2 shadow-inner text-left"
                    onClick={() => (selecting ? toggleSelected(card.book_id) : openDrawer(card))}
                    aria-label={t("Xem chi tiết {name}", { name: card.title || card.base_name })}
                  >
                    <BookOpen className="absolute left-1/2 top-1/2 h-7 w-7 -translate-x-1/2 -translate-y-1/2 text-accent/70" />
                    {entry ? (
                      <img
                        src={coverUrl(entry)}
                        alt=""
                        className="relative h-full w-full object-cover"
                        loading="lazy"
                        onError={(event) => { event.currentTarget.style.display = "none"; }}
                      />
                    ) : null}
                    {selecting ? (
                      <span className="absolute right-1 top-1 rounded-md bg-surface-3/90 p-1">
                        {isSelected ? <CheckSquare className="h-3.5 w-3.5 text-accent" /> : <Square className="h-3.5 w-3.5 text-muted" />}
                      </span>
                    ) : null}
                  </button>
                  <div className="flex min-w-0 flex-1 flex-col">
                    <h2
                      className="line-clamp-2 min-h-10 text-base font-semibold leading-5 text-ink"
                      title={entry?.name ? card.title + "\n" + entry.name : card.title || card.base_name}
                    >
                      {card.title || card.base_name}
                    </h2>
                    <div className="mt-2 flex flex-nowrap items-center gap-1.5 overflow-hidden">
                      <span className={cn("shrink-0 rounded-full border px-2 py-0.5 text-xs font-medium", statusStyle[cardStatus])}>
                        {statusLabel[cardStatus] || cardStatus}
                      </span>
                      {pills.slice(0, 2).map((pill) => (
                        <span key={pill.key} className={cn("flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-xs", pill.className)} title={pill.title}>
                          {pill.content}
                        </span>
                      ))}
                      {pills.length > 2 ? (
                        <span className="shrink-0 rounded-full bg-surface-3/70 px-2 py-0.5 text-xs text-faint" title={pills.slice(2).map((pill) => pill.title).join(" · ")}>
                          +{pills.length - 2}
                        </span>
                      ) : null}
                    </div>
                    <p className="mt-2 flex min-h-4 items-center gap-1.5 truncate text-xs text-faint">
                      <CalendarDays className="h-3 w-3 shrink-0" /> {formatFileDate(entry?.modified_at)}
                    </p>
                    <p className="mt-1 flex min-h-4 items-center gap-1.5 truncate text-xs">
                      {entry?.read && entry.read.chapter > 1 ? (
                        <span className="flex items-center gap-1.5 text-accent/80">
                          <BookOpen className="h-3 w-3 shrink-0" /> {t("Đọc tới chương {n}", { n: entry.read.chapter })}
                        </span>
                      ) : (
                        <span className="flex items-center gap-1.5 text-faint">
                          <BookOpen className="h-3 w-3 shrink-0" /> {t("Chưa đọc")}
                        </span>
                      )}
                    </p>
                  </div>
                </div>
                {entry ? (
                  <div className="mt-auto flex items-center gap-2 border-t border-line bg-surface-2/40 p-3">
                    <Link
                      className="btn btn-primary min-h-9 min-w-0 flex-1 px-3 text-xs shadow-sm shadow-accent/10"
                      // The selected version decides both the file and the
                      // chapter: its own position, not the card-wide summary.
                      to={`/read?path=${encodeURIComponent(entry.path)}${
                        (entry.read?.chapter ?? 0) > 1 ? `&n=${entry.read!.chapter}` : ""
                      }`}
                    >
                      <BookOpen className="h-3.5 w-3.5 shrink-0" />
                      <span className="truncate">
                        {(entry.read?.chapter ?? 0) > 1
                          ? t("Đọc tiếp chương {n}", { n: entry.read!.chapter })
                          : copy.library.read}
                      </span>
                    </Link>
                    {dl ? (
                      <button
                        type="button"
                        className="btn btn-ghost min-h-9 shrink-0 px-2 text-xs text-accent"
                        onClick={() => cancelOfflineDownload(entry.path)}
                        title={copy.offline.cancel}
                        aria-label={copy.offline.cancel}
                      >
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      </button>
                    ) : saved?.complete ? (
                      <span
                        className="flex min-h-9 shrink-0 items-center gap-1 rounded-lg border border-ok/25 bg-ok/10 px-2 text-xs font-medium text-ok"
                        title={`${copy.offline.done} · ${formatBytes(saved.bytes)}`}
                      >
                        <CircleCheck className="h-3.5 w-3.5" />
                      </span>
                    ) : null}
                    {/* The version picker lives in the footer: it is a real
                        choice (label, link and "đọc tới" all follow it), but in
                        the text column it made every multi-version card taller
                        than its neighbours and broke the grid's rhythm. */}
                    {(card.entries?.length ?? 0) > 1 ? (
                      <select
                        aria-label={t("Chọn phiên bản")}
                        className="input min-h-9 w-24 shrink-0 rounded-lg border-line-strong bg-surface-2/80 px-1.5 text-xs"
                        value={entry?.path || ""}
                        onChange={(event) => setVersions((prev) => ({ ...prev, [card.book_id]: event.target.value }))}
                      >
                        {(card.entries ?? []).map((item) => (
                          <option key={item.path} value={item.path}>
                            {statusLabel[item.status] || item.status}
                          </option>
                        ))}
                      </select>
                    ) : null}
                    <button
                      type="button"
                      className="btn btn-secondary min-h-9 shrink-0 px-2.5"
                      onClick={() => setMenuFor({ card, path: entry.path })}
                      aria-label={t("Thao tác khác cho {name}", { name: card.title || card.base_name })}
                      data-testid="card-menu-button"
                    >
                      <Ellipsis className="h-4 w-4" />
                    </button>
                  </div>
                ) : null}
              </m.article>
            );
          })}
        </div>
      )}

      {(library.data?.pages ?? 1) > 1 ? (
        <div className="flex items-center justify-center gap-3">
          <button
            className="btn btn-secondary min-h-9 px-3 text-xs"
            disabled={page <= 1}
            onClick={() => update({ page: page - 1 })}
          >
            <ChevronLeft className="h-3.5 w-3.5" /> {t("Trước")}
          </button>
          <span className="text-xs text-muted">
            {t("Trang {page}/{pages}", { page, pages: library.data?.pages ?? 1 })}
            {" · "}
            {library.data?.total ?? 0} {t("sách")}
          </span>
          <button
            className="btn btn-secondary min-h-9 px-3 text-xs"
            disabled={page >= (library.data?.pages ?? 1)}
            onClick={() => update({ page: page + 1 })}
          >
            {t("Sau")} <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>
      ) : null}

      {drawerCard ? (
        <BookDrawer
          card={drawerCard}
          selectedPath={chosen(drawerCard, versions)?.path}
          onClose={() => setDrawerCard(null)}
        />
      ) : null}

      <Dialog.Root open={Boolean(menuFor)} onOpenChange={(open) => { if (!open) setMenuFor(null); }}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm" />
          <Dialog.Content
            data-testid="card-menu"
            className="fixed inset-x-3 bottom-3 z-50 max-h-[85dvh] overflow-y-auto rounded-2xl border border-line bg-surface p-4 shadow-dialog outline-none sm:bottom-auto sm:left-1/2 sm:right-auto sm:top-1/2 sm:w-[26rem] sm:-translate-x-1/2 sm:-translate-y-1/2"
          >
            {(() => {
              if (!menuFor) return null;
              const { card } = menuFor;
              const entry = chosen(card, versions);
              const saved = entry ? offlineBooks.find((book) => book.path === entry.path) : undefined;
              const dl = entry ? offlineProgress[entry.path] : undefined;
              const resumeTarget = card.source
                ? (card.translations ?? [])
                  .filter((item) => (item.progress?.chapter || 0) > 0 && item.status !== "done")
                  .sort((a, b) => (b.progress?.chapter || 0) - (a.progress?.chapter || 0))[0]
                : undefined;
              const close = () => setMenuFor(null);
              return (
                <>
                  <div className="mb-3 flex items-start gap-3">
                    <div className="min-w-0 flex-1">
                      <Dialog.Title className="line-clamp-2 text-sm font-semibold text-ink">
                        {card.title || card.base_name}
                      </Dialog.Title>
                      <Dialog.Description className="mt-0.5 truncate text-xs text-muted">
                        {entry?.name || card.base_name}
                      </Dialog.Description>
                    </div>
                    <Dialog.Close asChild>
                      <button type="button" className="focus-ring -mr-1 -mt-1 flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2" aria-label={t("Đóng")}>
                        <X className="h-4 w-4" />
                      </button>
                    </Dialog.Close>
                  </div>

                  {(card.entries?.length ?? 0) > 1 ? (
                    <div className="mb-3">
                      <p className="mb-1.5 text-xs font-medium text-muted">{t("Phiên bản")}</p>
                      <div className="flex flex-wrap gap-1.5">
                        {(card.entries ?? []).map((item) => {
                          const active = item.path === (entry?.path || "");
                          return (
                            <button
                              key={item.path}
                              type="button"
                              aria-pressed={active}
                              onClick={() => { setVersions((prev) => ({ ...prev, [card.book_id]: item.path })); setMenuFor({ card, path: item.path }); }}
                              className={cn(
                                "focus-ring rounded-full border px-2.5 py-1 text-xs font-medium",
                                active ? "border-accent/50 bg-accent-soft text-accent" : "border-line text-muted hover:bg-surface-2 hover:text-ink",
                              )}
                              title={item.name}
                            >
                              {statusLabel[item.status] || item.status}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ) : null}

                  <div className="divide-y divide-line overflow-hidden rounded-xl border border-line">
                    <button
                      type="button"
                      className="focus-ring flex min-h-11 w-full items-center gap-3 px-3 text-left text-sm text-ink hover:bg-surface-2"
                      onClick={() => { close(); openDrawer(card); }}
                    >
                      <LibraryBig className="h-4 w-4 shrink-0 text-muted" /> {t("Xem chi tiết & mục lục")}
                    </button>
                    {entry ? (
                      <button
                        type="button"
                        className="focus-ring flex min-h-11 w-full items-center gap-3 px-3 text-left text-sm text-ink hover:bg-surface-2"
                        onClick={() => { close(); openPreview(card, entry); }}
                      >
                        <Eye className="h-4 w-4 shrink-0 text-muted" /> {t("Xem trước")}
                      </button>
                    ) : null}
                    {entry && !dl && !saved?.complete ? (
                      <button
                        type="button"
                        className="focus-ring flex min-h-11 w-full items-center gap-3 px-3 text-left text-sm text-ink hover:bg-surface-2"
                        onClick={() => { close(); startOffline(entry.path, card.title || entry.name); }}
                      >
                        <Download className="h-4 w-4 shrink-0 text-muted" />
                        {saved ? copy.offline.resume : t("Tải offline")}
                      </button>
                    ) : null}
                    {entry && dl ? (
                      <button
                        type="button"
                        className="focus-ring flex min-h-11 w-full items-center gap-3 px-3 text-left text-sm text-ink hover:bg-surface-2"
                        onClick={() => { close(); cancelOfflineDownload(entry.path); }}
                      >
                        <Loader2 className="h-4 w-4 shrink-0 animate-spin text-accent" />
                        {dl.chaptersTotal ? `${dl.chaptersDone}/${dl.chaptersTotal} · ` : ""}{formatBytes(dl.bytes)} · {copy.offline.cancel}
                      </button>
                    ) : null}
                    {entry && saved?.complete && !dl ? (
                      <button
                        type="button"
                        className="focus-ring flex min-h-11 w-full items-center gap-3 px-3 text-left text-sm text-ink hover:bg-surface-2"
                        onClick={() => { close(); startOffline(entry.path, card.title || entry.name, true); }}
                      >
                        <Download className="h-4 w-4 shrink-0 text-muted" />
                        {copy.offline.refresh}
                      </button>
                    ) : null}
                    {saved?.complete ? (
                      <p className="flex min-h-11 items-center gap-3 px-3 text-sm text-ok">
                        <CircleCheck className="h-4 w-4 shrink-0" /> {copy.offline.done} · {formatBytes(saved.bytes)}
                      </p>
                    ) : null}
                    {card.source ? (
                      <Link
                        to={`/jobs/new?input=${encodeURIComponent(card.source.path)}`}
                        onClick={close}
                        className="focus-ring flex min-h-11 items-center gap-3 px-3 text-sm text-ink hover:bg-surface-2"
                      >
                        <Languages className="h-4 w-4 shrink-0 text-muted" />
                        {t("Dịch từ đầu")}
                      </Link>
                    ) : null}
                    {card.source && resumeTarget ? (
                      <Link
                        to={`/jobs/new?input=${encodeURIComponent(card.source.path)}&output=${encodeURIComponent(resumeTarget.path)}&from=${resumeTarget.progress!.chapter + 1}`}
                        onClick={close}
                        className="focus-ring flex min-h-11 flex-wrap items-center gap-3 px-3 py-2 text-sm text-ink hover:bg-surface-2"
                      >
                        <Play className="h-4 w-4 shrink-0 text-muted" />
                        <span>{t("Dịch tiếp từ chương {n}", { n: resumeTarget.progress!.chapter + 1 })}</span>
                        <span className="text-xs text-faint">{t("theo checkpoint bản dịch")}</span>
                      </Link>
                    ) : null}
                  </div>
                  <p className="mt-3 text-xs leading-5 text-muted">
                    {t("Đọc tiếp tính theo vị trí đọc; dịch tiếp tính theo chương đã dịch xong.")}
                  </p>
                </>
              );
            })()}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      <Dialog.Root open={Boolean(preview)} onOpenChange={(open) => { if (!open) setPreview(null); }}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-50 flex max-h-[90dvh] w-[calc(100vw-1.5rem)] max-w-3xl -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-dialog outline-none">
            <div className="flex items-start gap-3 border-b border-line p-4 pr-12">
              <div className="min-w-0 flex-1">
                <Dialog.Title className="truncate text-base font-semibold text-ink">{preview?.title || t("Xem trước")}</Dialog.Title>
                <p className="mt-1 truncate font-mono text-xs text-muted">{preview?.name}</p>
              </div>
              <Dialog.Close asChild>
                <button className="absolute right-3 top-3 flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng")}>
                  <X className="h-4 w-4" />
                </button>
              </Dialog.Close>
            </div>
            <div className="min-h-0 flex-1 overflow-auto p-5">
              {previewQuery.isLoading ? (
                <div className="flex items-center gap-3 py-12 text-sm text-muted"><Loader2 className="h-4 w-4 animate-spin text-accent" /> {t("Đang tải chương…")}</div>
              ) : previewQuery.isError ? (
                <p className="text-sm text-danger">{previewQuery.error instanceof Error ? previewQuery.error.message : t("Không tải được chương.")}</p>
              ) : (
                <pre className="whitespace-pre-wrap font-serif text-base leading-7 text-ink">{previewQuery.data?.text || t("Chương trống.")}</pre>
              )}
            </div>
            <div className="flex items-center justify-between gap-3 border-t border-line p-3">
              <button
                className="btn btn-secondary min-h-9 px-3 text-xs"
                onClick={() => setPreview((prev) => prev ? { ...prev, chapter: Math.max(1, prev.chapter - 1) } : prev)}
                disabled={!preview || preview.chapter <= 1 || previewQuery.isFetching}
              >
                <ChevronLeft className="h-3.5 w-3.5" /> {t("Trước")}
              </button>
              <span className="text-xs text-muted">
                {t("Chương {n}", { n: preview?.chapter || 1 })}{previewQuery.data?.total ? ` / ${previewQuery.data.total}` : ""}
                {previewQuery.data?.shown ? ` · ${previewQuery.data.shown} ${t("ký tự")}` : ""}
              </span>
              <button
                className="btn btn-secondary min-h-9 px-3 text-xs"
                onClick={() => setPreview((prev) => prev ? { ...prev, chapter: prev.chapter + 1 } : prev)}
                disabled={!preview || Boolean(previewQuery.data && preview.chapter >= previewQuery.data.total) || previewQuery.isFetching}
              >
                {t("Sau")} <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      <Dialog.Root open={manageOpen} onOpenChange={setManageOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-50 flex max-h-[90dvh] w-[calc(100vw-1.5rem)] max-w-2xl -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-dialog outline-none">
            <div className="flex items-start gap-3 border-b border-line p-4 pr-12">
              <div className="min-w-0 flex-1">
                <Dialog.Title className="text-base font-semibold text-ink">{copy.offline.manageTitle}</Dialog.Title>
                <p className="mt-1 text-xs text-muted">
                  {offlineBooks.length
                    ? `${offlineBooks.length} · ${copy.offline.total}: ${formatBytes(offlineTotal)}`
                    : copy.offline.empty}
                </p>
              </div>
              <Dialog.Close asChild>
                <button className="absolute right-3 top-3 flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng")}>
                  <X className="h-4 w-4" />
                </button>
              </Dialog.Close>
            </div>
            <div className="min-h-0 flex-1 overflow-auto p-4">
              {!offlineBooks.length ? (
                <p className="py-10 text-center text-sm text-muted">{copy.offline.empty}</p>
              ) : (
                <ul className="space-y-2">
                  {offlineBooks.map((book) => (
                    <li key={book.path} className="flex items-center gap-3 rounded-xl border border-line bg-surface-2 p-3">
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium text-ink">{book.name}</p>
                        <p className="mt-0.5 truncate text-xs text-faint">
                          {formatBytes(book.bytes)} · {book.files} {copy.offline.files}
                          {book.updatedAt ? ` · ${copy.offline.updatedAt} ${new Date(book.updatedAt).toLocaleDateString()}` : ""}
                          {book.complete ? "" : ` · ${copy.offline.incomplete}`}
                        </p>
                      </div>
                      <Link
                        to={readerHrefFor(book.path)}
                        onClick={() => setManageOpen(false)}
                        className="focus-ring flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-xs font-medium text-ink hover:border-line-strong"
                        aria-label={`${copy.offline.read} ${book.name}`}
                      >
                        <BookOpen className="h-3.5 w-3.5" /> {copy.offline.read}
                      </Link>
                      <button
                        type="button"
                        className="focus-ring flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface hover:text-danger"
                        aria-label={copy.offline.remove}
                        title={copy.offline.remove}
                        onClick={() => {
                          // Removing an offline copy is local and cheap to redo,
                          // so it gets an undo window instead of a dialog.
                          const timer = window.setTimeout(() => { void removeOfflineBook(book.path); }, 6000);
                          toast.success(`${copy.offline.removeConfirm} ${book.name}`, {
                            label: t("Hoàn tác"),
                            onClick: () => window.clearTimeout(timer),
                          });
                        }}
                      >
                        <X className="h-4 w-4" />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </div>
  );
}
