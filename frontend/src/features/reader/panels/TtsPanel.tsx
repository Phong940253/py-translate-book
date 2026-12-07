/**
 * Read-aloud and background music: the transport, the pre-render cache, and the
 * music list. The cache controls live in `useTtsCacheControls` so this file only
 * says what the reader sees. */
import { AudioLines, ChevronLeft, ChevronRight, Download, Headphones, Loader2, Music2, Pause, Play, Square, Trash2, X } from "lucide-react";
import { formatBytes } from "../../../lib/api";
import { cn } from "../../../lib/cn";
import { confirmAction } from "../../../lib/dialog";
import { Link } from "react-router-dom";
import type { ReaderMeta, Track } from "../../../lib/api";
import { clamp } from "../../../lib/num";
import { chapterTitle } from "../chapterTitle";
import { formatEta } from "../formatEta";
import type { useOfflineAudio } from "../hooks/useOfflineAudio";
import type { useTtsCacheControls } from "../hooks/useTtsCacheControls";
import type { useReaderTts } from "../useReaderTts";
import { ReaderPanel } from "../ReaderPanel";
import * as Dialog from "@radix-ui/react-dialog";
import { t } from "../../../lib/i18n";

/** Short label so the list says how much of the library it is showing. */
function trackCount(count: number) {
  return `${count} bài`;
}

export function TtsPanel({
  ttsOpen,
  setTtsOpen,
  chapter,
  setChapter,
  currentParagraph,
  totalParagraphs,
  autoScroll,
  setAutoScroll,
  cache,
  offlineAudio,
  tts,
  meta,
  total,
  track,
  tracks,
  playTrack,
  musicPlaying,
  toggleMusic,
  backgroundMode,
  toggleBackgroundMode,
}: {
  ttsOpen: boolean;
  setTtsOpen: (open: boolean) => void;
  chapter: number | null;
  setChapter: (n: number) => void;
  currentParagraph: number;
  totalParagraphs: number;
  autoScroll: boolean;
  setAutoScroll: (on: boolean) => void;
  cache: ReturnType<typeof useTtsCacheControls>;
  offlineAudio: ReturnType<typeof useOfflineAudio>;
  tts: ReturnType<typeof useReaderTts>;
  meta?: ReaderMeta;
  total: number;
  track: Track | null;
  tracks: Track[];
  playTrack: (track: Track) => void;
  musicPlaying: boolean;
  toggleMusic: () => void;
  backgroundMode: boolean;
  toggleBackgroundMode: () => void;
}) {
  const cacheJob = cache.cacheStatus.data?.job;
  const cachePercent = cacheJob && cacheJob.chars_total
    ? Math.min(100, Math.round(((cacheJob.chars_done || 0) / cacheJob.chars_total) * 100))
    : 0;
  // Chapter range for the bulk delete. The two inputs keep the number the user
  // typed in the field they typed it in: sorting for display made "Đến chương"
  // appear to jump into "Từ chương" whenever the value was smaller than the
  // current start (reported on web and app). Only the *action* normalises, and
  // the server swaps a reversed range anyway.
  const totalChapters = meta?.total || 1;
  const rangeFrom = clamp(cache.cacheRangeFrom ?? chapter ?? 1, 1, totalChapters);
  const rangeTo = clamp(cache.cacheRangeTo ?? chapter ?? 1, 1, totalChapters);
  const rangeLo = Math.min(rangeFrom, rangeTo);
  const rangeHi = Math.max(rangeFrom, rangeTo);
  const cachedInRange = (cache.chapterCacheQuery.data?.chapters || []).filter(
    (item) => item.n >= rangeLo && item.n <= rangeHi,
  ).length;

  return (
    <>
      {/* TTS / music panel */}
      <ReaderPanel
        open={ttsOpen}
        onOpenChange={setTtsOpen}
        modal={false}
        contentClassName="fixed inset-x-0 bottom-0 top-24 z-[110] flex flex-col border-t border-line bg-surface shadow-dialog outline-none sm:inset-x-auto sm:inset-y-auto sm:right-0 sm:top-14 sm:h-[calc(100dvh-3.5rem)] sm:w-[min(94vw,26rem)] sm:border-l sm:border-t-0"
        overlayClassName="fixed inset-x-0 bottom-0 top-24 z-40 bg-black/55 backdrop-blur-sm sm:top-14"
        motion="right"
        drag
      >
        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div>
            <Dialog.Title className="flex items-center gap-2 text-base font-semibold text-ink"><Headphones className="h-4 w-4 text-accent" /> {t("Đọc aloud")}</Dialog.Title>
            <Dialog.Description className="mt-0.5 text-xs text-muted">{t("TTS cục bộ · lưu cache theo chương")}</Dialog.Description>
          </div>
          <Dialog.Close asChild>
            <button className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng TTS")}><X className="h-5 w-5" /></button>
          </Dialog.Close>
        </div>
        <div className="min-h-0 flex-1 space-y-6 overflow-y-auto p-5">
          <section className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <span className="label">{t("Giọng đọc")}</span>
              <span className={cn("text-xs", tts.status?.state === "ready" ? "text-ok" : "text-warning")}>
                {tts.status?.state === "ready" ? t("Sẵn sàng") : tts.status?.state === "loading" ? t("Đang nạp model…") : tts.status?.state === "error" ? t("Lỗi model") : t("Chưa nạp")}
              </span>
            </div>
            <select className="input" value={tts.voice} onChange={(event) => tts.setVoice(event.target.value)} disabled={!tts.voices.length}>
              {!tts.voices.length ? <option value="">{t("Đang tải giọng…")}</option> : null}
              {tts.voices.map((voice) => (
                <option key={voice.id} value={voice.id}>
                  {voice.label || voice.id}{voice.custom ? ` · ${t("của bạn")}` : ""}{voice.gender ? ` · ${voice.gender}` : ""}{voice.region ? ` · ${voice.region}` : ""}
                </option>
              ))}
            </select>
            {tts.notice ? <p className="text-xs text-muted">{tts.notice}</p> : null}
            {tts.error ? <p className="text-xs text-danger">{tts.error}</p> : null}
            {tts.status?.error ? <p className="text-xs text-danger">{tts.status.error}</p> : null}
            <div className="flex flex-wrap gap-2">
              <button className="btn btn-primary flex-1" onClick={tts.toggle}>
                {tts.state === "playing" ? <Pause className="h-4 w-4" /> : tts.state === "loading" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
                {tts.state === "playing" ? t("Tạm dừng") : tts.state === "paused" || tts.resumeItem != null ? t("Tiếp tục") : t("Đọc chương")}
              </button>
              <button className="btn btn-secondary" onClick={tts.stop} disabled={tts.state === "idle"} aria-label="Dừng"><Square className="h-4 w-4" /></button>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <button className="btn btn-secondary min-h-9 px-2 text-xs" onClick={() => tts.seek(-1)} disabled={tts.state === "idle"} aria-label={t("Đoạn trước")}>
                <ChevronLeft className="h-4 w-4" /> Đoạn trước
              </button>
              <button className="btn btn-secondary min-h-9 px-2 text-xs" onClick={() => tts.seek(1)} disabled={tts.state === "idle"} aria-label={t("Đoạn sau")}>
                Đoạn sau <ChevronRight className="h-4 w-4" />
              </button>
            </div>
            <button className="btn btn-ghost min-h-9 w-full text-xs" onClick={() => void tts.test()} disabled={tts.state !== "idle" || tts.testing || tts.status?.state !== "ready"}>
              {tts.testing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Headphones className="h-4 w-4" />}
              {tts.testing ? t("Đang nghe thử…") : t("Nghe thử giọng đọc")}
            </button>
            <p className="text-xs text-faint">Đoạn {currentParagraph || "—"} / {totalParagraphs || "—"} · {chapter ? chapterTitle(meta, chapter) : t("Chương")}</p>
          </section>

          <section>
            <div className="flex items-center justify-between">
              <label className="label" htmlFor="tts-rate">{t("Tốc độ đọc")}</label>
              <span className="text-xs tabular-nums text-muted">{tts.rate.toFixed(2)}×</span>
            </div>
            <input id="tts-rate" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="0.6" max="2" step="0.05" value={tts.rate} onChange={(event) => tts.setRate(Number(event.target.value))} />
            <label className="mt-4 flex items-center gap-2 text-sm text-muted">
              <input type="checkbox" className="h-4 w-4 accent-[var(--color-accent)]" checked={autoScroll} onChange={(event) => setAutoScroll(event.target.checked)} />
              Tự cuộn theo câu đang đọc
            </label>
          </section>

          <section className="rounded-xl border border-line bg-surface-2/50 p-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-ink">Cache TTS</h3>
              <span className="text-xs text-muted">{cache.cacheStatus.data?.disk ? `${formatBytes(cache.cacheStatus.data.disk.bytes || 0)} · ${cache.cacheStatus.data.disk.files || 0} file` : "—"}</span>
            </div>
            {cache.inspectCache.data ? (
              <p className="mt-2 text-xs text-muted">Chương {chapter}: {cache.inspectCache.data.cached}/{cache.inspectCache.data.pieces} đoạn đã có cache.</p>
            ) : null}
            <button
              className="btn btn-ghost mt-3 min-h-8 w-full px-2 text-xs"
              onClick={() => cache.setShowCachedChapters((value) => !value)}
            >
              {cache.showCachedChapters ? t("Ẩn chapter đã cache") : t("Xem chapter đã cache")}
            </button>
            {cache.showCachedChapters && cache.chapterCacheQuery.isLoading ? (
              <p className="mt-2 text-xs text-muted">{t("Đang tải danh sách chapter cache…")}</p>
            ) : null}
            {cache.showCachedChapters && cache.chapterCacheQuery.data?.chapters?.length ? (
              <div className="mt-3 max-h-52 space-y-1 overflow-y-auto rounded-lg border border-line p-2">
                {cache.chapterCacheQuery.data.chapters.map((item) => {
                  return (
                    <div key={item.n} className="flex items-center gap-1">
                      <button
                        className={cn(
                          "flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-surface-2",
                          item.n === chapter ? "bg-accent-soft text-accent" : "text-muted",
                        )}
                        onClick={() => setChapter(item.n)}
                      >
                        <span className="w-10 shrink-0 tabular-nums">#{item.n}</span>
                        <span className="min-w-0 flex-1 truncate">{formatBytes(item.bytes || 0)}</span>
                        <span className="shrink-0 tabular-nums text-ok">{item.cached} đoạn</span>
                      </button>
                      <button
                        className="focus-ring rounded-md p-1.5 text-faint hover:bg-danger/10 hover:text-danger"
                        title={`Xoá cache chương ${item.n}`}
                        aria-label={`Xoá cache chương ${item.n}`}
                        disabled={cache.deleteCacheChapter.isPending}
                        onClick={async () => {
                          const ok = await confirmAction({
                            title: t("Xoá cache TTS của chương {n}?", { n: item.n }),
                            description: t("Audio sẽ được tạo lại khi nghe chương này."),
                            confirmLabel: t("Xoá"),
                            danger: true,
                          });
                          if (ok) cache.deleteCacheChapter.mutate(item.n);
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  );
                })}
              </div>
            ) : null}
            {cache.showCachedChapters && !cache.chapterCacheQuery.isLoading && cache.chapterCacheQuery.data && !cache.chapterCacheQuery.data.chapters.length ? (
              <p className="mt-2 text-xs text-muted">{t("Chưa có chapter cache cho voice này.")}</p>
            ) : null}
            {cache.showCachedChapters && cache.chapterCacheQuery.isError ? <p className="mt-2 text-xs text-danger">{t("Không tải được danh sách chapter cache.")}</p> : null}
            {cacheJob ? (
              <div className="mt-3 space-y-2">
                <div className="flex items-center justify-between text-xs text-muted">
                  <span>
                    {cacheJob.state === "running"
                      ? (cacheJob.waiting_chapter
                        ? `Chờ dịch chương ${cacheJob.waiting_chapter}…`
                        : `Đang render chương ${cacheJob.ch_now || "…"} · ${cacheJob.workers || 1} engine${cacheJob.auto_workers ? t(" (tự động)") : ""}`)
                      : cacheJob.state}
                  </span>
                  <span>{cacheJob.ch_done || 0}/{cacheJob.chapters || 0} ch · ETA {formatEta(cacheJob.eta)}</span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-surface-3"><div className="h-full bg-accent transition-all" style={{ width: `${cachePercent}%` }} /></div>
                {cacheJob.state === "running" && cacheJob.active?.length ? (
                  <ul className="space-y-0.5 text-xs text-muted">
                    {cacheJob.active.map((slot) => (
                      <li key={slot.slot}>
                        Máy {slot.slot}: chương {slot.ch} · đoạn {slot.piece}/{slot.pieces}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <label className="min-w-20 flex-1 space-y-1">
                <span className="text-xs uppercase tracking-wide text-faint">{t("Số chương")}</span>
                <input className="input min-h-8 py-1 text-xs" type="number" min={1} max={999} value={cache.cacheChapters} onChange={(event) => cache.setCacheChapters(clamp(Number(event.target.value) || 1, 1, 999))} />
              </label>
              <label className="min-w-20 flex-1 space-y-1" title={t("0 = tự động theo độ dài chương (tối đa 3)")}>
                <span className="text-xs uppercase tracking-wide text-faint">Số engine</span>
                <input
                  className="input min-h-8 py-1 text-xs"
                  type="number"
                  min={0}
                  max={4}
                  value={cache.cacheEngines}
                  onChange={(event) => {
                    const next = clamp(Number(event.target.value) || 0, 0, 4);
                    cache.setCacheEngines(next);
                    try { localStorage.setItem("reader.cacheEngines", String(next)); } catch { /* quota */ }
                  }}
                />
              </label>
              <button className="btn btn-secondary min-h-8 px-2 text-xs" onClick={() => cache.startCache.mutate()} disabled={cache.startCache.isPending || cacheJob?.state === "running"}>Pre-render</button>
              <button className="btn btn-ghost min-h-8 px-2 text-xs" onClick={() => cache.stopCache.mutate()} disabled={cacheJob?.state !== "running"}>Dừng</button>
              <button className="btn btn-ghost min-h-8 px-2 text-xs text-danger" onClick={async () => {
                const ok = await confirmAction({
                  title: t("Xoá toàn bộ cache TTS?"),
                  description: t("Mọi chương sẽ phải tạo audio lại từ đầu."),
                  confirmLabel: t("Xoá tất cả"),
                  danger: true,
                });
                if (ok) cache.clearCache.mutate();
              }}>{t("Xoá")}</button>
            </div>
            <div className="mt-3 rounded-lg border border-line p-2">
              <p className="text-xs font-medium text-ink">{t("Xoá cache audio theo khoảng")}</p>
              <div className="mt-2 flex items-end gap-2">
                <label className="min-w-16 flex-1 space-y-1">
                  <span className="text-xs uppercase tracking-wide text-faint">{t("Từ chương")}</span>
                  <input
                    className="input min-h-8 py-1 text-xs"
                    type="number"
                    min={1}
                    max={total}
                    value={rangeFrom}
                    onChange={(event) => cache.setCacheRangeFrom(clamp(Number(event.target.value) || 1, 1, total))}
                  />
                </label>
                <label className="min-w-16 flex-1 space-y-1">
                  <span className="text-xs uppercase tracking-wide text-faint">{t("Đến chương")}</span>
                  <input
                    className="input min-h-8 py-1 text-xs"
                    type="number"
                    min={1}
                    max={total}
                    value={rangeTo}
                    onChange={(event) => cache.setCacheRangeTo(clamp(Number(event.target.value) || 1, 1, total))}
                  />
                </label>
              </div>
              <p className="mt-1 text-xs text-muted">
                {cache.showCachedChapters && cache.chapterCacheQuery.data
                  ? t("Trong khoảng: {n} chương đã cache.", { n: cachedInRange })
                  : t("Bật “Xem chapter đã cache” để thấy số chương có audio.")}
              </p>
              <button
                className="btn btn-ghost mt-2 min-h-8 w-full px-2 text-xs text-danger"
                disabled={cache.deleteCacheRange.isPending}
                onClick={async () => {
                  const ok = await confirmAction({
                    title: t("Xoá cache TTS chương {from}–{to}?", { from: rangeLo, to: rangeHi }),
                    description: t("Audio của các chương trong khoảng này sẽ được tạo lại khi nghe hoặc pre-render."),
                    confirmLabel: t("Xoá khoảng"),
                    danger: true,
                  });
                  if (ok) cache.deleteCacheRange.mutate({ from: rangeLo, to: rangeHi });
                }}
              >
                <Trash2 className="h-3.5 w-3.5" />
                {t("Xoá khoảng")}
              </button>
              {cache.deleteCacheRange.isError ? (
                <p className="mt-1 text-xs text-danger">
                  {cache.deleteCacheRange.error instanceof Error ? cache.deleteCacheRange.error.message : "Không xoá được khoảng này."}
                </p>
              ) : null}
            </div>
            {cacheJob?.skipped_chapters?.length ? (
              <p className="mt-2 text-xs text-warning">Bỏ qua {cacheJob.skipped_chapters.length} chương chưa dịch xong: {cacheJob.skipped_chapters.join(", ")}</p>
            ) : null}
            {cache.startCache.isError ? <p className="mt-2 text-xs text-danger">{cache.startCache.error instanceof Error ? cache.startCache.error.message : "Không bắt đầu được cache."}</p> : null}
          </section>

          <section className="rounded-xl border border-line bg-surface-2/50 p-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-ink"><Download className="h-4 w-4 text-accent" /> {t("Audio offline")}</h3>
              <span className="text-xs text-muted">
                {offlineAudio.entry ? `${formatBytes(offlineAudio.entry.bytes)} · ${offlineAudio.entry.chapters.length} ch` : "—"}
              </span>
            </div>
            <p className="mt-1 text-xs text-muted">
              {offlineAudio.manifestQuery.isLoading
                ? t("Đang tính dung lượng…")
                : offlineAudio.manifest
                  ? t("Cả sách: {n} chương · khoảng {size}. Chất lượng {q} kbps.", {
                    n: offlineAudio.manifest.total,
                    size: formatBytes(offlineAudio.manifest.bytes),
                    q: offlineAudio.q,
                  })
                  : t("Chưa lấy được dung lượng.")}
            </p>
            <div className="mt-2 flex flex-wrap items-end gap-2">
              <label className="min-w-16 flex-1 space-y-1">
                <span className="text-xs uppercase tracking-wide text-faint">{t("Từ chương")}</span>
                <input
                  className="input min-h-8 py-1 text-xs"
                  type="number"
                  min={1}
                  max={total}
                  value={offlineAudio.lo}
                  disabled={offlineAudio.busy}
                  onChange={(event) => offlineAudio.setRangeLo(clamp(Number(event.target.value) || 1, 1, total))}
                />
              </label>
              <label className="min-w-16 flex-1 space-y-1">
                <span className="text-xs uppercase tracking-wide text-faint">{t("Đến chương")}</span>
                <input
                  className="input min-h-8 py-1 text-xs"
                  type="number"
                  min={1}
                  max={total}
                  value={offlineAudio.hi}
                  disabled={offlineAudio.busy}
                  onChange={(event) => offlineAudio.setRangeHi(clamp(Number(event.target.value) || 1, 1, total))}
                />
              </label>
              <label className="min-w-16 space-y-1">
                <span className="text-xs uppercase tracking-wide text-faint">kbps</span>
                <select
                  className="input min-h-8 py-1 text-xs"
                  value={offlineAudio.q}
                  disabled={offlineAudio.busy}
                  onChange={(event) => offlineAudio.setQ(Number(event.target.value))}
                >
                  {offlineAudio.qualities.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
            </div>
            <div className="mt-2 flex gap-2">
              <button
                className="btn btn-secondary min-h-8 flex-1 px-2 text-xs"
                disabled={offlineAudio.busy || offlineAudio.manifestQuery.isLoading}
                onClick={() => void offlineAudio.start(offlineAudio.lo, offlineAudio.hi)}
              >
                {offlineAudio.busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
                {offlineAudio.busy ? t("Đang tải…") : t("Tải khoảng này")}
              </button>
              {offlineAudio.busy ? (
                <button className="btn btn-ghost min-h-8 px-2 text-xs" onClick={offlineAudio.cancel}>{t("Dừng")}</button>
              ) : (
                <button
                  className="btn btn-ghost min-h-8 px-2 text-xs text-danger"
                  disabled={offlineAudio.manifestQuery.isLoading}
                  onClick={() => void offlineAudio.start(1, total)}
                >{t("Tải cả sách")}</button>
              )}
            </div>
            {offlineAudio.running ? (
              <div className="mt-2 space-y-1">
                <div className="h-1.5 overflow-hidden rounded-full bg-surface-3">
                  <div className="h-full bg-accent transition-all" style={{ width: `${offlineAudio.running.pct}%` }} />
                </div>
                <p className="text-xs text-muted tabular-nums">
                  {offlineAudio.running.done}/{offlineAudio.running.total} chương · {formatBytes(offlineAudio.running.bytes)}
                </p>
              </div>
            ) : null}
            {offlineAudio.entry?.chapters.length ? (
              <button
                className="btn btn-ghost mt-2 min-h-8 w-full px-2 text-xs text-danger"
                disabled={offlineAudio.busy}
                onClick={async () => {
                  const ok = await confirmAction({
                    title: t("Xoá audio offline của sách này?"),
                    description: t("Máy sẽ phải tải lại khi muốn nghe offline."),
                    confirmLabel: t("Xoá"),
                    danger: true,
                  });
                  if (ok) await offlineAudio.remove();
                }}
              >
                <Trash2 className="h-3.5 w-3.5" /> {t("Xoá audio đã tải")}
              </button>
            ) : null}
            {offlineAudio.error ? <p className="mt-1 text-xs text-danger">{offlineAudio.error}</p> : null}
          </section>

          <section>
            <div className="flex items-center justify-between gap-2">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-ink"><Music2 className="h-4 w-4 text-accent" /> {t("Nhạc nền")}{tracks.length ? <span className="text-xs font-normal text-faint">{trackCount(tracks.length)}</span> : null}</h3>
              <div className="flex items-center gap-3">
                <button
                  className={cn(
                    "focus-ring flex h-8 w-8 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink",
                    backgroundMode && "bg-accent-soft text-accent",
                  )}
                  onClick={toggleBackgroundMode}
                  aria-label={backgroundMode ? t("Tắt chế độ phát nền tương thích") : t("Bật chế độ phát nền tương thích")}
                  aria-pressed={backgroundMode}
                  title={backgroundMode ? t("Tắt chế độ phát nền tương thích YouTube") : t("Bật chế độ phát nền tương thích YouTube")}
                >
                  <AudioLines className="h-4 w-4" />
                </button>
                <Link to="/music" className="text-xs text-accent hover:underline">{t("Quản lý")}</Link>
              </div>
            </div>
            {track ? (
              <div className="mt-2 flex items-center gap-2 rounded-xl border border-line bg-surface-2/50 p-2">
                <button className="flex h-9 w-9 items-center justify-center rounded-full bg-accent text-accent-ink" onClick={toggleMusic}>{musicPlaying ? <Pause className="h-4 w-4" /> : <Play className="ml-0.5 h-4 w-4" />}</button>
                <div className="min-w-0 flex-1"><p className="truncate text-xs font-medium text-ink">{track.title}</p><p className="truncate text-xs text-faint">{track.artist || "Nhạc nền"}</p></div>
              </div>
            ) : <p className="mt-2 text-xs text-muted">{t("Chưa chọn bài. Mở thư viện nhạc để phát dưới giọng đọc.")}</p>}
            {tracks.length ? (
              <div className="mt-2 max-h-44 space-y-1 overflow-y-auto pr-1">
                {/* Every track: the list scrolls, so an eight-item cap only hid
                    the rest of the library behind "Quản lý". */}
                {tracks.map((item) => (
                  <button key={item.id} className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs", item.id === track?.id ? "bg-accent-soft text-accent" : "text-muted hover:bg-surface-2 hover:text-ink")} onClick={() => playTrack(item)}>
                    <Music2 className="h-3.5 w-3.5 shrink-0" /><span className="truncate">{item.title}</span>
                  </button>
                ))}
              </div>
            ) : null}
          </section>
        </div>
      </ReaderPanel>
    </>
  );
}
