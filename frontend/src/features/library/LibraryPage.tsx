import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import {
  BookOpen,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  Download,
  Eye,
  HardDriveDownload,
  Languages,
  LibraryBig,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Search,
  Clock3,
  Trash,
  X,
} from "lucide-react";
import {
  formatBytes,
  getLibrary,
  previewBook,
  type LibraryEntry,
  type LibraryGroup,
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

const filters = [
  { id: "all", label: t("Tất cả") },
  { id: "done", label: t("Đã dịch") },
  { id: "partial", label: t("Đang dịch") },
  { id: "assumed", label: t("Bản dịch cũ") },
  { id: "untranslated", label: t("Bản gốc") },
];

type LibrarySort = "added" | "name" | "chapters" | "edited";

const sortOptions: Array<{ id: LibrarySort; label: string }> = [
  { id: "added", label: t("Ngày thêm") },
  { id: "name", label: t("Tên") },
  { id: "chapters", label: t("Số chương") },
  { id: "edited", label: t("Sửa lần cuối") },
];

function primaryEntry(group: LibraryGroup): LibraryEntry | null {
  return group.translations[0] ?? group.source ?? group.entries[0] ?? null;
}

function coverUrl(entry: LibraryEntry | null) {
  return entry ? `/api/books/cover?path=${encodeURIComponent(entry.path)}` : "";
}

function entryTimestamp(entry: LibraryEntry | null, field: "created_at" | "modified_at") {
  return entry?.[field] ?? 0;
}

function groupTimestamp(group: LibraryGroup, field: "created_at" | "modified_at") {
  return Math.max(...group.entries.map((entry) => entryTimestamp(entry, field)), 0);
}

function formatFileDate(timestamp: number | null | undefined) {
  if (!timestamp) return t("Không rõ ngày");
  return new Intl.DateTimeFormat("vi-VN", { dateStyle: "medium", timeStyle: "short" }).format(timestamp * 1000);
}

type PreviewState = {
  path: string;
  name: string;
  title: string;
  chapter: number;
};

export function LibraryPage() {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [sort, setSort] = useState<LibrarySort>("added");
  const [versions, setVersions] = useState<Record<string, string>>({});
  const [preview, setPreview] = useState<PreviewState | null>(null);
  const [manageOpen, setManageOpen] = useState(false);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const queryClient = useQueryClient();
  const library = useQuery({ queryKey: ["library", { chapters: true }], queryFn: () => getLibrary(false, true) });
  const offlineBooks = useOfflineBooks();
  const offlineProgress = useOfflineProgress();
  const offlineTotal = useMemo(
    () => offlineBooks.reduce((sum, book) => sum + book.bytes, 0),
    [offlineBooks],
  );

  const previewQuery = useQuery({
    queryKey: ["preview", preview?.path, preview?.chapter],
    queryFn: () => previewBook(preview!.path, preview!.chapter),
    enabled: Boolean(preview),
    staleTime: 60_000,
  });

  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const all = library.data?.groups ?? [];
    const filtered = all.filter((group) => {
      if (filter !== "all" && !group.entries.some((item) => item.status === filter)) return false;
      if (!needle) return true;
      return `${group.title} ${group.base_name} ${group.source?.name ?? ""} ${group.entries.map((item) => item.name).join(" ")}`.toLowerCase().includes(needle);
    });
    return filtered.sort((a, b) => {
      if (sort === "name") return a.title.localeCompare(b.title, "vi", { sensitivity: "base" });
      if (sort === "chapters") {
        const aChapters = Math.max(...a.entries.map((entry) => entry.chapters ?? 0), 0);
        const bChapters = Math.max(...b.entries.map((entry) => entry.chapters ?? 0), 0);
        return bChapters - aChapters || a.title.localeCompare(b.title, "vi", { sensitivity: "base" });
      }
      if (sort === "edited") {
        return groupTimestamp(b, "modified_at") - groupTimestamp(a, "modified_at")
          || a.title.localeCompare(b.title, "vi", { sensitivity: "base" });
      }
      return groupTimestamp(b, "created_at") - groupTimestamp(a, "created_at")
        || a.title.localeCompare(b.title, "vi", { sensitivity: "base" });
    });
  }, [filter, library.data?.groups, query, sort]);

  const counts = useMemo(() => {
    const out: Record<string, number> = { all: library.data?.groups.length ?? 0 };
    for (const group of library.data?.groups ?? []) {
      const status = primaryEntry(group)?.status || "untranslated";
      out[status] = (out[status] || 0) + 1;
    }
    return out;
  }, [library.data?.groups]);

  const chosen = (group: LibraryGroup) =>
    group.entries.find((item) => item.path === versions[group.base_name]) || primaryEntry(group);

  const openPreview = (group: LibraryGroup, entry: LibraryEntry) => {
    setPreview({ path: entry.path, name: entry.name, title: group.title, chapter: 1 });
  };

  const startOffline = (path: string, name: string) => {
    void downloadBook(path, name).then((result) => {
      if (!result.ok && !result.cancelled && result.error !== "already-downloading") {
        window.alert(copy.offline.failed);
      }
    });
  };

  const refreshLibrary = async () => {
    setRefreshBusy(true);
    try {
      const data = await getLibrary(true, true);
      queryClient.setQueryData(["library", { chapters: true }], data);
    } catch (error) {
      window.alert(error instanceof Error ? error.message : t("Không thể làm mới thư viện."));
    } finally {
      setRefreshBusy(false);
    }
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
          <button className="btn btn-secondary shrink-0" onClick={() => void refreshLibrary()} disabled={library.isFetching || refreshBusy}>
            <RefreshCw className={cn("h-4 w-4", (library.isFetching || refreshBusy) && "animate-spin")} />
            {copy.library.refresh}
          </button>
        </div>
        <label className="flex items-center gap-2 text-xs text-muted">
          <span className="shrink-0">Sắp xếp</span>
          <select className="input min-h-8 flex-1 py-1 text-xs sm:max-w-xs" value={sort} onChange={(event) => setSort(event.target.value as LibrarySort)}>
            {sortOptions.map((option) => <option key={option.id} value={option.id}>{option.label}{option.id === "added" ? " " + t("mới nhất trước") : ""}</option>)}
          </select>
        </label>
      </div>

      <div className="card space-y-3 p-4">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
          <input
            className="input pl-9"
            type="search"
            placeholder={copy.library.search}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <div className="flex flex-wrap gap-2">
          {filters.map((item) => (
            <button
              key={item.id}
              type="button"
              className={cn(
                "rounded-full border px-3 py-1.5 text-xs font-medium transition",
                filter === item.id
                  ? "border-accent bg-accent-soft text-accent"
                  : "border-line bg-surface-2 text-muted hover:border-line-strong hover:text-ink",
              )}
              onClick={() => setFilter(item.id)}
              aria-pressed={filter === item.id}
            >
              {item.label}
              <span className="ml-1.5 text-[10px] opacity-70">{counts[item.id] ?? 0}</span>
            </button>
          ))}
        </div>
      </div>

      {library.isLoading ? (
        <div className="card flex items-center gap-3 p-8 text-sm text-muted">
          <Loader2 className="h-4 w-4 animate-spin text-accent" /> {copy.library.loading}
        </div>
      ) : library.isError ? (
        <div className="card p-8 text-sm text-danger">
          {library.error instanceof Error ? library.error.message : t("Không tải được thư viện.")}
        </div>
      ) : !groups.length ? (
        <div className="card p-10 text-center">
          <LibraryBig className="mx-auto h-10 w-10 text-faint" />
          <p className="mt-3 text-sm text-muted">{copy.library.empty}</p>
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {groups.map((group) => {
            const entry = chosen(group);
            const status = entry?.status ?? "untranslated";
            const showVersion = group.entries.length > 1;
            const dl = entry ? offlineProgress[entry.path] : undefined;
            const saved = entry ? offlineBooks.find((book) => book.path === entry.path) : undefined;
            // The output with the furthest checkpoint: "continue this one" is
            // the only action a half-translated book needs.
            const resumeTarget = group.source
              ? group.translations
                .filter((item) => (item.progress?.chapter || 0) > 0 && item.status !== "done")
                .sort((a, b) => (b.progress?.chapter || 0) - (a.progress?.chapter || 0))[0]
              : undefined;
            return (
              <article key={group.base_name} className="group relative flex h-full min-w-0 flex-col overflow-hidden rounded-2xl border border-line bg-gradient-to-br from-surface via-surface to-surface-2/60 shadow-lg shadow-black/10 transition duration-200 hover:-translate-y-0.5 hover:border-accent/40 hover:shadow-xl hover:shadow-black/20">
                <div className="flex min-w-0 gap-4 p-4 pb-3">
                  <div className="relative h-32 w-[5.5rem] shrink-0 overflow-hidden rounded-xl border border-line-strong bg-gradient-to-br from-accent-soft via-surface-3 to-surface-2 shadow-inner">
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
                  </div>
                  <div className="flex min-w-0 flex-1 flex-col">
                    <h2 className="line-clamp-2 text-base font-semibold leading-6 text-ink" title={group.title}>
                      {group.title || group.base_name}
                    </h2>
                    <div className="mt-1 line-clamp-2 text-[11px] leading-4 text-muted" title={entry?.name || group.base_name}>{entry?.name || group.base_name}</div>
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-medium", statusStyle[status])}>
                        {statusLabel[status] || status}
                      </span>
                      {entry?.chapters ? <span className="rounded-full bg-surface-3/70 px-2 py-0.5 text-[11px] text-faint">{entry.chapters} {t("chương")}</span> : null}
                    </div>
                    <div className="mt-2 space-y-1 text-[10px] text-faint">
                      <p className="flex items-center gap-1.5"><Clock3 className="h-3 w-3 shrink-0" /> {formatFileDate(entry?.modified_at)}</p>
                      <p className="flex items-center gap-1.5"><CalendarDays className="h-3 w-3 shrink-0" /> {formatFileDate(entry?.created_at)}</p>
                    </div>
                    {showVersion ? (
                      <label className="mt-2 block">
                        <span className="sr-only">{t("Chọn phiên bản")}</span>
                        <select
                          className="input min-h-8 rounded-lg border-line-strong bg-surface-2/80 py-1 text-[11px]"
                          value={entry?.path || ""}
                          onChange={(event) => setVersions((prev) => ({ ...prev, [group.base_name]: event.target.value }))}
                        >
                          {group.entries.map((item) => (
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
                      to={`/read?path=${encodeURIComponent(entry.path)}`}
                    >
                      <BookOpen className="h-3.5 w-3.5" /> {copy.library.read}
                    </Link>
                    <button className="btn btn-secondary min-h-9 px-3 text-xs" onClick={() => openPreview(group, entry)}>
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
                        onClick={() => startOffline(entry.path, group.title || entry.name)}
                        title={saved ? copy.offline.incomplete : undefined}
                      >
                        <Download className="h-3.5 w-3.5" />
                        {saved ? copy.offline.resume : copy.offline.download}
                      </button>
                    )}
                    {group.source ? (
                      <Link
                        className="btn btn-ghost min-h-9 w-fit flex-none px-3 text-xs text-muted hover:text-accent"
                        to={`/jobs/new?input=${encodeURIComponent(group.source.path)}`}
                        title={t("Tạo job dịch từ bản gốc")}
                      >
                        <Languages className="h-3.5 w-3.5" /> {t("Dịch")}
                      </Link>
                    ) : null}
                    {group.source && resumeTarget ? (
                      <Link
                        className="btn btn-secondary min-h-9 w-fit flex-none px-3 text-xs"
                        to={`/jobs/new?input=${encodeURIComponent(group.source.path)}&output=${encodeURIComponent(resumeTarget.path)}&from=${resumeTarget.progress!.chapter + 1}`}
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

      <Dialog.Root open={Boolean(preview)} onOpenChange={(open) => { if (!open) setPreview(null); }}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-50 flex max-h-[90dvh] w-[calc(100vw-1.5rem)] max-w-3xl -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-2xl outline-none">
            <div className="flex items-start gap-3 border-b border-line p-4 pr-12">
              <div className="min-w-0 flex-1">
                <Dialog.Title className="truncate text-base font-semibold text-ink">{preview?.title || "Xem trước"}</Dialog.Title>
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
                <p className="text-sm text-danger">{previewQuery.error instanceof Error ? previewQuery.error.message : "Không tải được chương."}</p>
              ) : (
                <pre className="whitespace-pre-wrap font-serif text-[15px] leading-7 text-ink">{previewQuery.data?.text || "Chương trống."}</pre>
              )}
            </div>
            <div className="flex items-center justify-between gap-3 border-t border-line p-3">
              <button
                className="btn btn-secondary min-h-9 px-3 text-xs"
                onClick={() => setPreview((prev) => prev ? { ...prev, chapter: Math.max(1, prev.chapter - 1) } : prev)}
                disabled={!preview || preview.chapter <= 1 || previewQuery.isFetching}
              >
                <ChevronLeft className="h-3.5 w-3.5" /> Trước
              </button>
              <span className="text-xs text-muted">
                Chương {preview?.chapter || 1}{previewQuery.data?.total ? ` / ${previewQuery.data.total}` : ""}
                {previewQuery.data?.shown ? ` · ${previewQuery.data.shown} ký tự` : ""}
              </span>
              <button
                className="btn btn-secondary min-h-9 px-3 text-xs"
                onClick={() => setPreview((prev) => prev ? { ...prev, chapter: prev.chapter + 1 } : prev)}
                disabled={!preview || Boolean(previewQuery.data && preview.chapter >= previewQuery.data.total) || previewQuery.isFetching}
              >
                Sau <ChevronRight className="h-3.5 w-3.5" />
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
                        <Trash className="h-4 w-4" />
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
