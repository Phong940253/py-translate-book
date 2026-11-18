import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import {
  BookOpen,
  CalendarDays,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  Download,
  Eye,
  FolderPlus,
  HardDriveDownload,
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
import {
  cancelOfflineDownload,
  downloadBook,
  removeOfflineBook,
  useOfflineBooks,
  useOfflineProgress,
} from "../../lib/offline";
import { t } from "../../lib/i18n";
import { useToast, errorMessage } from "../../lib/toast";
import { BookDrawer } from "./BookDrawer";
import { ContentSearch } from "./ContentSearch";

const PAGE_SIZE = 24;

const statusStyle: Record<string, string> = {
  done: "bg-emerald-500/12 text-emerald-300 border-emerald-500/25",
  partial: "bg-amber-500/12 text-amber-300 border-amber-500/25",
  assumed: "bg-sky-500/12 text-sky-300 border-sky-500/25",
  untranslated: "bg-surface-2 text-muted border-line",
};

const statusLabel: Record<string, string> = {
  done: t("Đã dịch"),
  partial: t("Đang dịch"),
  assumed: t("Bản dịch cũ"),
  untranslated: t("Bản gốc"),
};

type LibrarySort = "added" | "name" | "chapters" | "edited" | "read";

const sortOptions: Array<{ id: LibrarySort; label: string }> = [
  { id: "added", label: t("Ngày thêm") },
  { id: "name", label: t("Tên") },
  { id: "chapters", label: t("Số chương") },
  { id: "edited", label: t("Sửa lần cuối") },
  { id: "read", label: t("Đọc gần đây") },
];

function coverUrl(entry: LibraryEntry | null) {
  return entry ? `/api/books/cover?path=${encodeURIComponent(entry.path)}` : "";
}

function formatFileDate(timestamp: number | null | undefined) {
  if (!timestamp) return t("Không rõ ngày");
  return new Intl.DateTimeFormat("vi-VN", { dateStyle: "medium", timeStyle: "short" }).format(timestamp * 1000);
}

type PreviewState = { path: string; name: string; title: string; chapter: number };

export function LibraryPage() {
  const [params, setParams] = useSearchParams();
  // Filters live in the URL: a filtered library can be bookmarked, shared and
  // survives the back button, which is what people expect from a search page.
  const query = params.get("q") ?? "";
  const status = params.get("status") ?? "all";
  const sort = (params.get("sort") as LibrarySort) || "added";
  const page = Math.max(1, Number(params.get("page") || 1));
  const collection = params.get("collection");

  const [searchDraft, setSearchDraft] = useState(query);
  const [preview, setPreview] = useState<PreviewState | null>(null);
  const [manageOpen, setManageOpen] = useState(false);
  const [drawerCard, setDrawerCard] = useState<LibraryCard | null>(null);
  const [showContentSearch, setShowContentSearch] = useState(false);
  const [selecting, setSelecting] = useState(false);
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

  const update = (next: Record<string, string | number | null>) => {
    const merged = new URLSearchParams(params);
    for (const [key, value] of Object.entries(next)) {
      if (value === null || value === "" || value === "all" || (key === "page" && Number(value) === 1)) {
        merged.delete(key);
      } else {
        merged.set(key, String(value));
      }
    }
    setParams(merged, { replace: true });
  };

  // Debounce typing → URL. 250 ms is enough that a fast typist issues one query.
  useEffect(() => {
    setSearchDraft(query);
  }, [query]);

  useEffect(() => {
    if (searchDraft === query) return;
    const timer = window.setTimeout(() => update({ q: searchDraft, page: 1 }), 250);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchDraft]);

  const itemsParams = useMemo(
    () => ({
      q: query,
      status: status === "all" ? "" : status,
      sort,
      page,
      perPage: PAGE_SIZE,
      collection: collection ? Number(collection) : null,
    }),
    [collection, page, query, sort, status],
  );

  const library = useQuery({
    queryKey: ["library-items", itemsParams],
    queryFn: () => getLibraryItems(itemsParams),
    // While the index is being built the list is empty: poll until it is not.
    refetchInterval: (result) =>
      result.state.data?.indexing || result.state.data?.scanning ? 2000 : false,
  });

  const continueShelf = useQuery({
    queryKey: ["library-continue"],
    queryFn: () => getContinueReading(6),
    // The shelf is a reading position, and reading happens on another device
    // too — a minute-old shelf is wrong often enough to notice.
    staleTime: 15_000,
    refetchInterval: 30_000,
  });

  const collections = useQuery({
    queryKey: ["library-collections"],
    queryFn: getCollections,
  });

  const scanStatus = useQuery({
    queryKey: ["library-status"],
    queryFn: getLibraryStatus,
    refetchInterval: (result) => (result.state.data?.scanning ? 2000 : false),
  });

  const previewQuery = useQuery({
    queryKey: ["preview", preview?.path, preview?.chapter],
    queryFn: () => previewBook(preview!.path, preview!.chapter),
    enabled: Boolean(preview),
    staleTime: 60_000,
  });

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

  const chosen = (card: LibraryCard, versions: Record<string, string>): LibraryEntry | null =>
    (card.entries ?? []).find((item) => item.path === versions[card.book_id])
    ?? card.preferred
    ?? (card.entries ?? [])[0]
    ?? null;

  const [versions, setVersions] = useState<Record<string, string>>({});

  const openPreview = (card: LibraryCard, entry: LibraryEntry) => {
    setPreview({ path: entry.path, name: entry.name, title: card.title, chapter: 1 });
  };

  const startOffline = (path: string, name: string) => {
    void downloadBook(path, name).then((result) => {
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
    const name = window.prompt(t("Tên bộ sưu tập mới"));
    if (!name || !name.trim()) return;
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
    if (!window.confirm(t("Xoá bộ sưu tập này? Sách vẫn còn trong thư viện."))) return;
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
          <h1 className="mt-2 text-3xl font-bold tracking-tight text-ink sm:text-4xl">{copy.library.title}</h1>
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
              <span className="ml-0.5 rounded-full bg-accent-soft px-1.5 py-0.5 text-[10px] font-semibold text-accent">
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

      {showShelf && continueShelf.data?.items?.length ? (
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
                  <p className="line-clamp-2 text-[13px] font-medium leading-5 text-ink">{card.title || card.base_name}</p>
                  <p className="mt-1 text-[11px] text-muted">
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
      ) : null}

      <div className="card space-y-3 p-4">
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
        <div className="flex flex-wrap items-center gap-2">
          {filters.map((item) => (
            <button
              key={item.id}
              type="button"
              className={cn(
                "rounded-full border px-3 py-1.5 text-xs font-medium transition",
                status === item.id
                  ? "border-accent bg-accent-soft text-accent"
                  : "border-line bg-surface-2 text-muted hover:border-line-strong hover:text-ink",
              )}
              onClick={() => update({ status: item.id, page: 1 })}
              aria-pressed={status === item.id}
            >
              {item.label}
              <span className="ml-1.5 text-[10px] opacity-70">{item.count}</span>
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
          <button
            type="button"
            className={cn(
              "rounded-full border px-3 py-1.5 text-xs font-medium transition",
              showContentSearch ? "border-accent bg-accent-soft text-accent" : "border-line bg-surface-2 text-muted hover:text-ink",
            )}
            onClick={() => setShowContentSearch(!showContentSearch)}
            aria-pressed={showContentSearch}
          >
            {t("Tìm trong nội dung")}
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
          <span className="ml-auto text-[11px] text-faint">
            {t("Bulk dịch / pre-cache để sau: mỗi bản dịch chiếm nhiều RAM.")}
          </span>
        </div>
      ) : null}

      {library.data?.indexing || (scanStatus.data?.scanning && !cards.length) ? (
        <div className="card flex items-center gap-3 p-6 text-sm text-muted" data-testid="library-indexing">
          <Loader2 className="h-4 w-4 animate-spin text-accent" />
          {t("Đang lập chỉ mục thư viện lần đầu… danh sách sẽ tự hiện ra.")}
        </div>
      ) : library.isLoading ? (
        <div className="card flex items-center gap-3 p-8 text-sm text-muted">
          <Loader2 className="h-4 w-4 animate-spin text-accent" /> {copy.library.loading}
        </div>
      ) : library.isError ? (
        <div className="card p-8 text-sm text-danger">
          {library.error instanceof Error ? library.error.message : t("Không tải được thư viện.")}
        </div>
      ) : !cards.length ? (
        <div className="card p-10 text-center">
          <LibraryBig className="mx-auto h-10 w-10 text-faint" />
          <p className="mt-3 text-sm text-muted">{query || status !== "all" ? t("Không có sách nào khớp bộ lọc.") : copy.library.empty}</p>
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {cards.map((card) => {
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
            return (
              <article
                key={card.book_id}
                data-testid="library-card"
                className={cn(
                  "group relative flex h-full min-w-0 flex-col overflow-hidden rounded-2xl border bg-gradient-to-br from-surface via-surface to-surface-2/60 shadow-lg shadow-black/10 transition duration-200 hover:-translate-y-0.5 hover:shadow-xl hover:shadow-black/20",
                  isSelected ? "border-accent/70 ring-1 ring-accent/40" : "border-line hover:border-accent/40",
                )}
              >
                <div className="flex min-w-0 gap-4 p-4 pb-3">
                  <button
                    type="button"
                    className="relative h-32 w-[5.5rem] shrink-0 overflow-hidden rounded-xl border border-line-strong bg-gradient-to-br from-accent-soft via-surface-3 to-surface-2 shadow-inner text-left"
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
                    <h2 className="line-clamp-2 text-base font-semibold leading-6 text-ink" title={card.title}>
                      {card.title || card.base_name}
                    </h2>
                    <div className="mt-1 line-clamp-2 text-[11px] leading-4 text-muted" title={entry?.name || card.base_name}>
                      {entry?.name || card.base_name}
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-medium", statusStyle[cardStatus])}>
                        {statusLabel[cardStatus] || cardStatus}
                      </span>
                      {entry?.chapters ? (
                        <span className="rounded-full bg-surface-3/70 px-2 py-0.5 text-[11px] text-faint">{entry.chapters} {t("chương")}</span>
                      ) : null}
                      {card.audio.chapters ? (
                        <span className="flex items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-300" title={formatBytes(card.audio.bytes)}>
                          <Headphones className="h-3 w-3" /> {card.audio.chapters}
                        </span>
                      ) : null}
                      {card.duplicate ? (
                        <span className="rounded-full border border-amber-500/25 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-300" title={t("Có file khác cùng nội dung")}>
                          {t("Trùng")}
                        </span>
                      ) : null}
                    </div>
                    <div className="mt-2 space-y-1 text-[10px] text-faint">
                      <p className="flex items-center gap-1.5"><CalendarDays className="h-3 w-3 shrink-0" /> {formatFileDate(entry?.modified_at)}</p>
                      {card.read ? (
                        <p className="flex items-center gap-1.5 text-accent/80">
                          <BookOpen className="h-3 w-3 shrink-0" /> {t("Đọc tới chương {n}", { n: card.read.chapter })}
                        </p>
                      ) : null}
                    </div>
                    {(card.entries?.length ?? 0) > 1 ? (
                      <label className="mt-2 block">
                        <span className="sr-only">{t("Chọn phiên bản")}</span>
                        <select
                          className="input min-h-8 rounded-lg border-line-strong bg-surface-2/80 py-1 text-[11px]"
                          value={entry?.path || ""}
                          onChange={(event) => setVersions((prev) => ({ ...prev, [card.book_id]: event.target.value }))}
                        >
                          {(card.entries ?? []).map((item) => (
                            <option key={item.path} value={item.path}>
                              {statusLabel[item.status] || item.status} · {item.name}
                            </option>
                          ))}
                        </select>
                      </label>
                    ) : null}
                  </div>
                </div>
                {entry ? (
                  <div className="mt-auto flex flex-wrap gap-2 border-t border-line bg-surface-2/40 p-3">
                    <Link
                      className="btn btn-primary min-h-9 flex-1 px-3 text-xs shadow-sm shadow-accent/10"
                      // The position wins over the preferred entry: opening the
                      // translation on chapter 1 while the reader stopped at
                      // chapter 400 is not "continue reading".
                      to={card.read
                        ? `/read?path=${encodeURIComponent(card.read.path || entry.path)}${card.read.chapter > 1 ? `&n=${card.read.chapter}` : ""}`
                        : `/read?path=${encodeURIComponent(entry.path)}`}
                    >
                      <BookOpen className="h-3.5 w-3.5" />
                      {card.read?.chapter && card.read.chapter > 1
                        ? t("Đọc tiếp chương {n}", { n: card.read.chapter })
                        : copy.library.read}
                    </Link>
                    <button className="btn btn-secondary min-h-9 px-3 text-xs" onClick={() => openPreview(card, entry)}>
                      <Eye className="h-3.5 w-3.5" /> {t("Xem trước")}
                    </button>
                    {dl ? (
                      <button
                        type="button"
                        className="btn btn-secondary min-h-9 px-3 text-xs"
                        onClick={() => cancelOfflineDownload(entry.path)}
                        title={copy.offline.cancel}
                      >
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        {dl.chaptersTotal ? `${dl.chaptersDone}/${dl.chaptersTotal} · ` : ""}
                        {formatBytes(dl.bytes)}
                      </button>
                    ) : saved?.complete ? (
                      <span
                        className="flex min-h-9 items-center gap-1.5 rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-3 text-xs font-medium text-emerald-300"
                        title={`${copy.offline.done} · ${formatBytes(saved.bytes)}`}
                      >
                        <CircleCheck className="h-3.5 w-3.5" /> {copy.offline.done}
                      </span>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-ghost min-h-9 px-3 text-xs"
                        onClick={() => startOffline(entry.path, card.title || entry.name)}
                        title={saved ? copy.offline.incomplete : undefined}
                      >
                        <Download className="h-3.5 w-3.5" />
                        {saved ? copy.offline.resume : copy.offline.download}
                      </button>
                    )}
                    {card.source ? (
                      <Link
                        className="btn btn-ghost min-h-9 w-fit flex-none px-3 text-xs text-muted hover:text-accent"
                        to={`/jobs/new?input=${encodeURIComponent(card.source.path)}`}
                        title={t("Tạo job dịch từ bản gốc")}
                      >
                        <Languages className="h-3.5 w-3.5" /> {t("Dịch")}
                      </Link>
                    ) : null}
                    {card.source && resumeTarget ? (
                      <Link
                        className="btn btn-secondary min-h-9 w-fit flex-none px-3 text-xs"
                        to={`/jobs/new?input=${encodeURIComponent(card.source.path)}&output=${encodeURIComponent(resumeTarget.path)}&from=${resumeTarget.progress!.chapter + 1}`}
                        title={t("Tiếp tục bản dịch dở từ checkpoint")}
                      >
                        <Play className="h-3.5 w-3.5" /> {t("Tiếp chương {n}", { n: resumeTarget.progress!.chapter + 1 })}
                      </Link>
                    ) : null}
                  </div>
                ) : null}
              </article>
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

      {drawerCard ? <BookDrawer card={drawerCard} onClose={() => setDrawerCard(null)} /> : null}

      <Dialog.Root open={Boolean(preview)} onOpenChange={(open) => { if (!open) setPreview(null); }}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-50 flex max-h-[90dvh] w-[calc(100vw-1.5rem)] max-w-3xl -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-2xl outline-none">
            <div className="flex items-start gap-3 border-b border-line p-4 pr-12">
              <div className="min-w-0 flex-1">
                <Dialog.Title className="truncate text-base font-semibold text-ink">{preview?.title || t("Xem trước")}</Dialog.Title>
                <p className="mt-1 truncate font-mono text-[11px] text-muted">{preview?.name}</p>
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
                <pre className="whitespace-pre-wrap font-serif text-[15px] leading-7 text-ink">{previewQuery.data?.text || t("Chương trống.")}</pre>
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
          <Dialog.Content className="fixed left-1/2 top-1/2 z-50 flex max-h-[90dvh] w-[calc(100vw-1.5rem)] max-w-2xl -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-2xl outline-none">
            <div className="flex items-start gap-3 border-b border-line p-4 pr-12">
              <div className="min-w-0 flex-1">
                <Dialog.Title className="text-base font-semibold text-ink">{copy.offline.manageTitle}</Dialog.Title>
                <p className="mt-1 text-[11px] text-muted">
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
                        <p className="mt-0.5 truncate text-[11px] text-faint">
                          {formatBytes(book.bytes)} · {book.files} {copy.offline.files}
                          {book.updatedAt ? ` · ${copy.offline.updatedAt} ${new Date(book.updatedAt).toLocaleDateString()}` : ""}
                          {book.complete ? "" : ` · ${copy.offline.incomplete}`}
                        </p>
                      </div>
                      <button
                        type="button"
                        className="focus-ring flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface hover:text-danger"
                        aria-label={copy.offline.remove}
                        title={copy.offline.remove}
                        onClick={() => {
                          if (window.confirm(`${copy.offline.removeConfirm}\n${book.name}`)) {
                            void removeOfflineBook(book.path);
                          }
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
