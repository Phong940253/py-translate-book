import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import { ReaderPanel } from "./ReaderPanel";
import {
  AlignJustify,
  AlignLeft,
  AudioLines,
  ArrowLeft,
  Bot,
  ChevronLeft,
  ChevronRight,
  Ellipsis,
  Headphones,
  Highlighter,
  Keyboard,
  ListTree,
  Loader2,
  Maximize2,
  Minimize2,
  Minus,
  Music2,
  Pause,
  Play,
  Plus,
  RotateCcw,
  Search,
  Settings2,
  Square,
  StickyNote,
  Trash2,
  X,
} from "lucide-react";
import {
  createAnnotation,
  deleteAnnotation,
  type AnnotationPart,
  formatBytes,
  getAnnotations,
  getReaderChapter,
  getReaderMeta,
  getReaderState,
  getTtsCacheStatus,
  inspectTtsCache,
  inspectTtsCacheChapters,
  lookupReaderText,
  saveReaderState,
  searchReaderBook,
  startTtsCache,
  stopTtsCache,
  clearTtsCache,
  deleteTtsCacheChapter,
  deleteTtsCacheRange,
  updateAnnotation,
  type Annotation,
  type ReaderMeta,
  type ReaderSearchHit,
  type ReaderState,
  type TtsChapterCacheStatus,
} from "../../lib/api";
import { cn } from "../../lib/cn";
import { rememberBook } from "../../lib/lastBook";
import { markChapterRead, markChapterVisit, recordReading, startReadingSession } from "../../lib/readingStats";
import { useTheme } from "../../lib/theme";
import { currentTrack, usePlayerStore } from "../music/playerStore";
import {
  READER_MARK_CSS,
  applyAnnotations,
  buildBlockMap,
  clearQueryMarks,
  findQuote,
  focusQueryHit,
  highlightQuery,
  selectionInfo,
  type BlockMap,
} from "./readerDom";
import { useReaderTts } from "./useReaderTts";
import { t } from "../../lib/i18n";
import { confirmAction, promptText } from "../../lib/dialog";
import { useToast } from "../../lib/toast";

type ReaderSettings = {
  size: number;
  lh: number;
  width: number;
  margin: number;
  /** Paragraph gap in line-height units, and first-line indent in em. */
  gap: number;
  indent: number;
  ls: number;
  align: "left" | "justify";
  family: "serif" | "sans";
  breakWords: boolean;
  overrideFont: boolean;
  pageTheme: "app" | "light" | "sepia" | "dark" | "black" | "custom" | "deep-yellow";
  customBg: string;
  customFg: string;
  mode: "scroll" | "page";
  columns: 1 | 2;
};

const SETTINGS_KEY = "v2.reader.settings";
const defaultSettings: ReaderSettings = {
  size: 19,
  lh: 1.78,
  width: 760,
  margin: 24,
  gap: 0.75,
  indent: 0,
  ls: 0,
  align: "left",
  family: "serif",
  breakWords: false,
  overrideFont: false,
  pageTheme: "app",
  customBg: "#f7f3e8",
  customFg: "#312b22",
  mode: "scroll",
  columns: 1,
};

function loadSettings(): ReaderSettings {
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (!raw) return defaultSettings;
    const parsed = JSON.parse(raw) as Partial<ReaderSettings>;
    return { ...defaultSettings, ...parsed };
  } catch {
    return defaultSettings;
  }
}

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

function chapterTitle(meta: ReaderMeta | undefined, n: number) {
  return meta?.chapters.find((chapter) => chapter.n === n)?.title || `Chương ${n}`;
}

const pageThemes: Array<{ id: ReaderSettings["pageTheme"]; label: string; swatch: string; bg?: string; fg?: string }> = [
  { id: "app", label: "Theo WebUI", swatch: "bg-gradient-to-br from-[#151a22] to-[#f3f5f8]" },
  { id: "light", label: t("Sáng"), swatch: "bg-[#f5f6fa]", bg: "#f5f6fa", fg: "#202633" },
  { id: "sepia", label: "Sepia", swatch: "bg-[#f3ead9]", bg: "#f3ead9", fg: "#3d3225" },
  { id: "dark", label: t("Tối"), swatch: "bg-[#151a22]", bg: "#151a22", fg: "#e7e9ee" },
  { id: "black", label: t("Đen"), swatch: "bg-black", bg: "#000000", fg: "#d8d8d8" },
  { id: "deep-yellow", label: t("Đậm vàng"), swatch: "bg-[#FFB300]", bg: "#FFB300", fg: "#000000" },
  { id: "custom", label: t("Tùy chỉnh"), swatch: "bg-gradient-to-br from-amber-200 to-sky-300" },
];

const annotationColors: Array<{ id: Annotation["color"]; label: string; className: string }> = [
  { id: "yellow", label: t("Vàng"), className: "bg-yellow-400" },
  { id: "green", label: t("Xanh lá"), className: "bg-ok" },
  { id: "blue", label: t("Xanh dương"), className: "bg-info" },
  { id: "pink", label: t("Hồng"), className: "bg-pink-400" },
];

function formatEta(seconds?: number | null) {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return `${minutes}m ${rest}s`;
}

type Selection = {
  item: number | null;
  quote: string;
  pre: string;
  post: string;
  /** One entry per paragraph the selection touches (see `selectionInfo`). */
  parts?: AnnotationPart[];
};

export function ReaderPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const path = searchParams.get("path") || "";
  const requestedChapter = Number(searchParams.get("n") || "");
  const { theme } = useTheme();
  const frameRef = useRef<HTMLIFrameElement>(null);
  const ttsBarRef = useRef<HTMLDivElement>(null);
  const readerRef = useRef<HTMLDivElement>(null);
  const blocksRef = useRef<BlockMap>({ byItem: new Map(), byElement: new Map() });
  const bootedRef = useRef(false);
  const lastRequestedRef = useRef(requestedChapter);
  const statsPathRef = useRef<string | null>(null);
  const statsTickRef = useRef(Date.now());
  const statsChaptersRef = useRef(new Set<string>());
  const [chapter, setChapter] = useState<number | null>(null);
  const [frameReady, setFrameReady] = useState(0);
  const [tocOpen, setTocOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [ttsOpen, setTtsOpen] = useState(false);
  const [annOpen, setAnnOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [lookupOpen, setLookupOpen] = useState(false);
  const [tocQuery, setTocQuery] = useState("");
  const [settings, setSettings] = useState<ReaderSettings>(loadSettings);
  const [autoScroll, setAutoScroll] = useState(() => {
    try { return localStorage.getItem("v2.reader.autoscroll") !== "0"; } catch { return true; }
  });
  const [selection, setSelection] = useState<Selection | null>(null);
  const [selectionNote, setSelectionNote] = useState("");
  const [footnote, setFootnote] = useState<{ text: string; id: string } | null>(null);
  const [annFocus, setAnnFocus] = useState<string | null>(null);
  const [searchScope, setSearchScope] = useState<"book" | "chapter">("book");
  const [searchQ, setSearchQ] = useState("");
  const [searchResult, setSearchResult] = useState<ReaderSearchHit | null>(null);
  const [searchBusy, setSearchBusy] = useState(false);
  const [chapterHits, setChapterHits] = useState<HTMLElement[]>([]);
  const [hitIndex, setHitIndex] = useState(0);
  const [pendingQuery, setPendingQuery] = useState<{ q: string; ch: number } | null>(null);
  const [cacheChapters, setCacheChapters] = useState(50);
  // 0 = auto: the job picks 1-3 engines per chapter by its size.
  const [cacheEngines, setCacheEngines] = useState(() => {
    try {
      return clamp(Number(localStorage.getItem("reader.cacheEngines")) || 0, 0, 4);
    } catch { return 0; }
  });
  const [showCachedChapters, setShowCachedChapters] = useState(false);
  // Range delete: null = follow the chapter currently being read.
  const [cacheRangeFrom, setCacheRangeFrom] = useState<number | null>(null);
  const [cacheRangeTo, setCacheRangeTo] = useState<number | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const track = usePlayerStore(currentTrack);
  const musicTrackId = usePlayerStore((state) => state.currentId);
  const tracks = usePlayerStore((state) => state.tracks);
  const musicPlaying = usePlayerStore((state) => state.playing);
  const musicVolume = usePlayerStore((state) => state.volume);
  const backgroundMode = usePlayerStore((state) => state.backgroundMode);
  const playTrack = usePlayerStore((state) => state.playTrack);
  const setMusicVolume = usePlayerStore((state) => state.setVolume);
  const setBackgroundMode = usePlayerStore((state) => state.setBackgroundMode);
  const toggleBackgroundMode = () => {
    const enabled = !backgroundMode;
    window.dispatchEvent(new CustomEvent("v2-bgm-background-mode", { detail: { enabled } }));
    setBackgroundMode(enabled);
  };
  const toggleMusic = usePlayerStore((state) => state.toggle);

  type PanelName = "toc" | "search" | "tts" | "annotations" | "settings";
  const openPanel = useCallback((panel: PanelName | null) => {
    setTocOpen(panel === "toc");
    setSearchOpen(panel === "search");
    setTtsOpen(panel === "tts");
    setAnnOpen(panel === "annotations");
    setSettingsOpen(panel === "settings");
    if (panel === "toc") setTocQuery("");
    if (panel === null) setShortcutsOpen(false);
  }, []);

  const toggleFullscreen = useCallback(async () => {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  }, []);

  useEffect(() => {
    const update = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", update);
    return () => document.removeEventListener("fullscreenchange", update);
  }, []);

  const metaQuery = useQuery({
    queryKey: ["reader-meta", path],
    queryFn: () => getReaderMeta(path),
    enabled: Boolean(path),
    staleTime: 60_000,
  });
  // Reading state is shared: it lives in `<book>.reader.json` on the server, so
  // a phone and a desktop reading the same book write to one file. Polling it is
  // what turns that file into actual sync — without the poll each device only
  // saw the position it had when the page was opened, and its debounced save
  // (built on that stale copy) could overwrite the other device's progress.
  const stateQuery = useQuery({
    queryKey: ["reader-state", path],
    queryFn: () => getReaderState(path),
    enabled: Boolean(path),
    staleTime: 0,
    refetchInterval: 8_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
  const chapterQuery = useQuery({
    queryKey: ["reader-chapter", path, chapter],
    queryFn: () => getReaderChapter(path, chapter!),
    enabled: Boolean(path && chapter),
    staleTime: 10 * 60_000,
  });
  const annotationsQuery = useQuery({
    queryKey: ["reader-annotations", path],
    queryFn: () => getAnnotations(path),
    enabled: Boolean(path),
  });
  const anns = annotationsQuery.data?.anns ?? [];
  const meta = metaQuery.data;
  // savedParagraphRef: holds the item index we want to resume TTS from when the
  // chapter matching stateQuery.data?.pos?.ch first loads. Initialized lazily
  // so we pick it up even after stateQuery resolves.
  const savedParagraphRef = useRef<number | null>(null);
  // pendingRestoreRef: the chapter we're waiting to load before restoring TTS
  const pendingRestoreRef = useRef<number | null>(null);

  const total = meta?.total ?? 0;
  const items = chapterQuery.data?.items ?? [];

  useEffect(() => {
    if (!path || !meta || !chapter) return;
    if (statsPathRef.current !== path) {
      startReadingSession({
        path,
        title: meta.title,
        author: meta.author,
        totalChapters: meta.total,
      });
      statsPathRef.current = path;
      statsTickRef.current = Date.now();
      statsChaptersRef.current = new Set();
    }

    const chapterKey = `${path}:${chapter}`;
    if (!statsChaptersRef.current.has(chapterKey)) {
      statsChaptersRef.current.add(chapterKey);
      markChapterRead(path);
      markChapterVisit(path, chapter);
    }

    const flush = () => {
      const now = Date.now();
      const elapsed = Math.min(30, Math.max(0, (now - statsTickRef.current) / 1000));
      statsTickRef.current = now;
      if (document.visibilityState !== "visible" || elapsed < 1) return;
      recordReading({
        path,
        title: meta.title,
        author: meta.author,
        seconds: elapsed,
        chapter,
        totalChapters: meta.total,
      });
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") statsTickRef.current = Date.now();
      else flush();
    };
    const timer = window.setInterval(flush, 15_000);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      flush();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [chapter, meta, path]);

  // autoPlayRef: when set to true the reader will speakFrom(0) after the next chapter finishes loading
  const autoPlayRef = useRef(false);
  // The chapter whose document is actually inside the iframe. Auto-advance
  // must never start speaking into the previous document.
  const loadedChapterRef = useRef<number | null>(null);
  const [loadedChapter, setLoadedChapter] = useState<number | null>(null);
  // Hold latest chapter & total in refs so the onEnd callback is always fresh
  const chapterRef = useRef(chapter);
  const totalRef = useRef(total);
  useEffect(() => { chapterRef.current = chapter; }, [chapter]);
  useEffect(() => { totalRef.current = total; }, [total]);

  // One chapter jump used by the auto-advance and by the lock-screen
  // next/previous keys, so both paths stay identical.
  const jumpChapter = useCallback((delta: 1 | -1) => {
    const ch = chapterRef.current;
    const tot = totalRef.current;
    if (!ch || !tot) return;
    const target = clamp(ch + delta, 1, tot);
    if (target === ch) return;
    autoPlayRef.current = true;
    // goChapter is stable (useCallback), but we can't call it here directly
    // because it's declared below. We drive the chapter change via a small event.
    setChapter(target);
  }, []);

  const tts = useReaderTts({
    path,
    chapter,
    items,
    frameRef,
    blocksRef,
    autoScroll,
    bookTitle: meta?.title,
    author: meta?.author,
    onNextChapter: useCallback(() => jumpChapter(1), [jumpChapter]),
    onPrevChapter: useCallback(() => jumpChapter(-1), [jumpChapter]),
    onEnd: useCallback(() => jumpChapter(1), [jumpChapter]),
  });

  // Height of the read-aloud bar, published for the same reason MusicPlayer
  // publishes `--bgm-bar-height`: the selection toolbar is fixed at the bottom
  // and used to be placed over these bars instead of above them.
  useEffect(() => {
    const root = document.documentElement;
    const bar = ttsBarRef.current;
    if (!bar) {
      root.style.removeProperty("--tts-bar-height");
      return;
    }
    const update = () => root.style.setProperty("--tts-bar-height", `${bar.getBoundingClientRect().height}px`);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(bar);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--tts-bar-height");
    };
  }, [tts.state]);

  const cacheStatus = useQuery({
    queryKey: ["tts-cache-status"],
    queryFn: getTtsCacheStatus,
    enabled: ttsOpen,
    refetchInterval: (query) => (query.state.data?.job?.state === "running" ? 1500 : false),
  });
  const inspectCache = useQuery({
    queryKey: ["tts-cache-inspect", path, chapter, tts.voice],
    queryFn: () => inspectTtsCache(path, chapter!, tts.voice),
    enabled: ttsOpen && Boolean(path && chapter),
    staleTime: 10_000,
  });
  const chapterCacheQuery = useQuery({
    queryKey: ["tts-cache-chapters", path, tts.voice],
    queryFn: () => inspectTtsCacheChapters(path, tts.voice),
    enabled: ttsOpen && showCachedChapters && Boolean(path),
    staleTime: 10_000,
    refetchInterval: (query) => (query.state.data?.job?.state === "running" ? 5_000 : false),
  });

  const createAnn = useMutation({
    mutationFn: (color: Annotation["color"]) => {
      if (!selection || !chapter) throw new Error(t("Chưa chọn đoạn văn."));
      return createAnnotation(path, {
        ch: chapter,
        item: selection.item,
        quote: selection.quote,
        pre: selection.pre,
        post: selection.post,
        parts: selection.parts?.length ? selection.parts : undefined,
        color,
        note: selectionNote.trim(),
      });
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["reader-annotations", path] });
      clearSelection();
    },
  });
  const deleteAnn = useMutation({
    mutationFn: (id: string) => deleteAnnotation(path, id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["reader-annotations", path] }),
  });
  const editAnn = useMutation({
    mutationFn: (ann: Annotation) => updateAnnotation(path, ann),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["reader-annotations", path] }),
  });
  const lookup = useMutation({
    mutationFn: (selected: Selection) =>
      lookupReaderText(selected.quote, `${selected.pre} ${selected.quote} ${selected.post}`.trim()),
    onSuccess: () => setLookupOpen(true),
    onError: () => setLookupOpen(true),
  });

  const startCache = useMutation({
    mutationFn: () => startTtsCache(path, chapter!, cacheChapters, tts.voice, cacheEngines),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-status"] });
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-inspect"] });
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-chapters"] });
    },
  });
  const stopCache = useMutation({
    mutationFn: stopTtsCache,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-status"] });
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-chapters"] });
    },
  });
  const deleteCacheChapter = useMutation({
    mutationFn: (ch: number) => deleteTtsCacheChapter(path, ch, tts.voice),
    onSuccess: (_data, ch) => {
      // Drop the row from the cached list instead of refetching it: rebuilding
      // that listing walks the whole TTS store on the server (~4 s on a large
      // cache), which is what made the delete button feel stuck.
      queryClient.setQueryData<{ voice: string; chapters: TtsChapterCacheStatus[] }>(
        ["tts-cache-chapters", path, tts.voice],
        (prev) => (prev ? { ...prev, chapters: prev.chapters.filter((item) => item.n !== ch) } : prev),
      );
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-status"] });
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-inspect"] });
    },
  });
  const deleteCacheRange = useMutation({
    mutationFn: (range: { from: number; to: number }) =>
      deleteTtsCacheRange(path, range.from, range.to, tts.voice),
    onSuccess: (_data, range) => {
      // Same reasoning as the single-chapter delete: prune the known list
      // locally (a refetch rebuilds the whole listing on the server).
      queryClient.setQueryData<{ voice: string; chapters: TtsChapterCacheStatus[] }>(
        ["tts-cache-chapters", path, tts.voice],
        (prev) =>
          prev
            ? {
                ...prev,
                chapters: prev.chapters.filter((item) => item.n < range.from || item.n > range.to),
              }
            : prev,
      );
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-status"] });
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-inspect"] });
    },
  });
  const clearCache = useMutation({
    mutationFn: clearTtsCache,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-status"] });
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-inspect"] });
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-chapters"] });
    },
  });

  useEffect(() => {
    bootedRef.current = false;
    lastRequestedRef.current = Number.NaN;
    setChapter(null);
    setFrameReady(0);
    if (path) rememberBook(path);
  }, [path]);

  useEffect(() => {
    if (!meta) return;
    const fromUrl = Number.isFinite(requestedChapter) && requestedChapter > 0 ? requestedChapter : null;
    if (fromUrl) {
      if (!bootedRef.current) {
        bootedRef.current = true;
        lastRequestedRef.current = requestedChapter;
        setChapter(clamp(fromUrl, 1, meta.total));
      }
      return;
    }

    if (stateQuery.isLoading || bootedRef.current) return;
    bootedRef.current = true;
    const savedCh = Number(stateQuery.data?.pos?.ch) || null;
    const savedItem = stateQuery.data?.pos?.item ?? null;
    // Queue TTS restore only if there's a saved paragraph index
    if (savedItem != null && savedCh != null) {
      savedParagraphRef.current = savedItem;
      pendingRestoreRef.current = savedCh;
    }
    setChapter(clamp(savedCh ?? 1, 1, meta.total));
  }, [meta, requestedChapter, stateQuery.data?.pos?.ch, stateQuery.data?.pos?.item, stateQuery.isLoading]);

  useEffect(() => {
    if (!meta || !Number.isFinite(requestedChapter) || requestedChapter <= 0) return;
    if (requestedChapter === lastRequestedRef.current) return;
    lastRequestedRef.current = requestedChapter;
    setChapter(clamp(requestedChapter, 1, meta.total));
  }, [meta, requestedChapter]);

  // --- two-device sync ---------------------------------------------------
  // The state sidecar is shared, so the only missing piece was noticing it: this
  // device polls it (15 s and on focus) and follows the other one forward.
  const toast = useToast();
  const lastInteractionRef = useRef(0);
  const handledRevRef = useRef(0);
  const pendingRemoteRef = useRef<{ rev: number; ch: number } | null>(null);

  useEffect(() => {
    const mark = () => { lastInteractionRef.current = Date.now(); };
    const events = ["pointerdown", "keydown", "wheel", "touchstart"];
    for (const name of events) window.addEventListener(name, mark, { passive: true, capture: true });
    return () => {
      for (const name of events) window.removeEventListener(name, mark, { capture: true });
    };
  }, []);

  // Applying a jump mid-sentence is worse than a small delay: wait until this
  // device has been untouched for 30 s (it is the one the user is not reading).
  const applyRemotePosition = useCallback(() => {
    const pending = pendingRemoteRef.current;
    if (!pending || !meta) return;
    if (Date.now() - lastInteractionRef.current < 30_000) return;
    pendingRemoteRef.current = null;
    handledRevRef.current = pending.rev;
    autoPlayRef.current = false;
    setChapter(clamp(pending.ch, 1, meta.total));
    toast.info(t("Đã đồng bộ vị trí đọc từ thiết bị khác: chương {n}", { n: pending.ch }));
  }, [meta, toast]);

  useEffect(() => {
    const remote = stateQuery.data;
    if (!remote?.rev || !chapter || !meta) return;
    if (remote.rev === handledRevRef.current) return;
    const remoteCh = Number(remote.pos?.ch) || 0;
    if (!remoteCh) return;
    // Only forward: following the other device backwards would undo a page the
    // reader here just opened. Backward moves wait for this device to save next.
    if (remoteCh <= chapter) {
      handledRevRef.current = remote.rev;
      pendingRemoteRef.current = null;
      return;
    }
    pendingRemoteRef.current = { rev: remote.rev, ch: remoteCh };
    applyRemotePosition();
  }, [stateQuery.data, chapter, meta, applyRemotePosition]);

  useEffect(() => {
    // The refetch interval is the background path; coming back to this tab is the
    // moment the user expects it to be current, so ask right away.
    const onVisibility = () => {
      if (document.visibilityState !== "visible") return;
      lastInteractionRef.current = Date.now() - 60_000;
      void stateQuery.refetch();
      applyRemotePosition();
    };
    const retry = window.setInterval(applyRemotePosition, 4_000);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("focus", onVisibility);
    return () => {
      window.clearInterval(retry);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("focus", onVisibility);
    };
  }, [applyRemotePosition, stateQuery]);

  useEffect(() => {
    if (!chapter || !path) return;
    if (searchParams.get("path") === path && searchParams.get("n") === String(chapter)) return;
    const timer = window.setTimeout(() => {
      const current = new URLSearchParams(searchParams);
      current.set("path", path);
      current.set("n", String(chapter));
      setSearchParams(current, { replace: true });
    }, 120);
    return () => window.clearTimeout(timer);
  }, [chapter, path, searchParams, setSearchParams]);

  // Latest position this device saw (own or the other device's), so a save keeps
  // fields like `item` that this write is not about.
  const knownPosRef = useRef<ReaderState["pos"]>({});
  useEffect(() => {
    if (stateQuery.data?.pos) knownPosRef.current = stateQuery.data.pos;
  }, [stateQuery.data?.pos]);

  useEffect(() => {
    if (!chapter || !path) return;
    const timer = window.setTimeout(() => {
      const pos: NonNullable<ReaderState["pos"]> = {
        ...(knownPosRef.current ?? {}),
        v: 2,
        ch: chapter,
        pct: total ? Math.max(1, Math.min(100, Math.round((chapter * 100) / total))) : undefined,
      };
      if (tts.currentItem != null) pos.item = tts.currentItem;
      knownPosRef.current = pos;
      // The server merges, so sending only `pos` + `settings` cannot revert
      // anything the other device saved.
      void saveReaderState(path, { pos, settings }).catch(() => undefined);
    }, 300);
    return () => window.clearTimeout(timer);
    // `total` only decides the percentage; re-saving on every chapter is enough.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chapter, path, settings, tts.currentItem]);

  useEffect(() => {
    try {
      localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
    } catch {
      // ignore private mode / quota
    }
  }, [settings]);

  useEffect(() => {
    try { localStorage.setItem("v2.reader.autoscroll", autoScroll ? "1" : "0"); } catch { /* ignore */ }
  }, [autoScroll]);

  // After the chapter iframe finishes loading, either:
  //  (a) auto-play from the beginning if we just auto-advanced from the previous chapter, or
  //  (b) restore TTS to a saved paragraph position
  useEffect(() => {
    if (!frameReady || !chapter) return;
    if (autoPlayRef.current) {
      // Wait for the new chapter's own document *and* items: speaking into
      // the previous document (or an empty item list) leaves the session
      // silent and burns the pending auto-advance.
      if (items.length === 0) return;
      if (loadedChapterRef.current !== chapter) return;
      autoPlayRef.current = false;
      tts.speakFrom(0);
      return;
    }
    if (pendingRestoreRef.current !== chapter) return;
    const item = savedParagraphRef.current;
    if (item == null) return;
    if (items.length === 0) return;
    if (loadedChapterRef.current !== chapter) return;
    pendingRestoreRef.current = null;
    savedParagraphRef.current = null;
    tts.speakFrom(item);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [frameReady, chapter, items, loadedChapter]);

  useEffect(() => {
    // Keep the read-aloud session alive across an automatic chapter change:
    // the previous chapter's audio already ended, and the effect above may
    // have started the next one in the same commit — stopping here silenced
    // it, so the reader went quiet on every chapter boundary.
    if (!autoPlayRef.current) tts.stop();
    setFrameReady(0);
    setSelection(null);
    setChapterHits([]);
    setHitIndex(0);
    setPendingQuery(null);
    setAnnFocus(null);
    setFootnote(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chapter]);

  const docUrl = useMemo(() => {
    if (!path || !chapter) return "";
    const params = new URLSearchParams({ path, n: String(chapter) });
    // The PWA service worker owns the whole origin, so this navigation — and
    // the res? subresources the document loads — are cached for offline reading.
    return `/api/reader/doc?${params.toString()}`;
  }, [path, chapter]);

  const clearSelection = useCallback(() => {
    frameRef.current?.contentWindow?.getSelection()?.removeAllRanges();
    setSelection(null);
    setSelectionNote("");
  }, []);

  const closeFootnote = useCallback(() => {
    const doc = frameRef.current?.contentDocument;
    for (const mark of Array.from(doc?.querySelectorAll(".rd-fnmark") || [])) mark.classList.remove("rd-fnmark");
    setFootnote(null);
  }, [frameRef]);

  const applyFrameTheme = useCallback(() => {
    const frame = frameRef.current;
    const doc = frame?.contentDocument;
    if (!doc) return;
    const root = doc.documentElement;
    const body = doc.body;
    const computed = getComputedStyle(document.documentElement);
    const appBg = computed.getPropertyValue("--color-bg").trim();
    const appFg = computed.getPropertyValue("--color-ink").trim();
    const accent = computed.getPropertyValue("--color-accent").trim();
    const preset = pageThemes.find((item) => item.id === settings.pageTheme);
    const bg = settings.pageTheme === "custom" ? settings.customBg : preset?.bg || appBg;
    const fg = settings.pageTheme === "custom" ? settings.customFg : preset?.fg || appFg;
    const family = computed
      .getPropertyValue(settings.family === "sans" ? "--font-sans" : "--font-reading")
      .trim() || (settings.family === "sans" ? "ui-sans-serif, system-ui, sans-serif" : "Georgia, Cambria, serif");
    root.style.setProperty("--rd-bg", bg);
    root.style.setProperty("--rd-fg", fg);
    root.style.setProperty("--rd-fam", family);
    root.style.setProperty("--rd-size", `${settings.size}px`);
    root.style.setProperty("--rd-lh", String(settings.lh));
    root.style.setProperty("--rd-w", `${settings.width}px`);
    root.style.setProperty("--rd-ls", `${settings.ls}px`);
    root.style.setProperty("--rd-padx", `${settings.margin}px`);
    root.style.setProperty("--rd-pad-y", `${Math.max(settings.margin, 16)}px`);
    root.style.setProperty("--rd-align", settings.align);
    root.style.setProperty("--rd-gap", String(settings.gap));
    root.style.setProperty("--rd-indent", `${settings.indent}em`);
    root.style.setProperty("--rd-ow", settings.breakWords ? "break-word" : "normal");
    root.style.colorScheme = fg && bg && bg.toLowerCase() !== "#f5f6fa" && bg.toLowerCase() !== "#f3ead9" ? "dark" : "light";
    root.classList.toggle("rd-force", settings.overrideFont);
    body.classList.toggle("rd-has-player", Boolean(track));
    body.style.background = bg;
    body.style.color = fg;
    let style = doc.getElementById("rd-v2-accent") as HTMLStyleElement | null;
    if (!style) {
      style = doc.createElement("style");
      style.id = "rd-v2-accent";
      doc.head.append(style);
    }
    style.textContent = `:root{--rd-bg:${bg};--rd-fg:${fg}} a{color:${accent}} ::selection{background:${accent}55} body.rd-has-player .rd-content{padding-bottom:168px}`;
    let marks = doc.getElementById("rd-v2-marks") as HTMLStyleElement | null;
    if (!marks) {
      marks = doc.createElement("style");
      marks.id = "rd-v2-marks";
      doc.head.append(marks);
    }
    marks.textContent = READER_MARK_CSS;

    const content = doc.querySelector<HTMLElement>(".rd-content");
    if (content) {
      if (settings.mode === "page") {
        content.style.height = "calc(100dvh - 8px)";
        content.style.columnCount = String(settings.columns);
        content.style.columnGap = "48px";
        content.style.columnFill = "auto";
        content.style.overflow = "hidden";
        content.style.width = "100%";
        content.style.maxWidth = "none";
        content.style.scrollBehavior = "smooth";
        body.style.overflow = "hidden";
      } else {
        content.style.height = "";
        content.style.columnCount = "";
        content.style.columnGap = "";
        content.style.columnFill = "";
        content.style.overflow = "";
        content.style.width = "";
        content.style.maxWidth = "";
        content.style.scrollBehavior = "";
        body.style.overflow = "";
      }
    }

    if (!root.dataset.v2Bound) {
      root.dataset.v2Bound = "1";
      doc.addEventListener("click", (event) => {
        const target = event.target as Element | null;
        const link = target?.closest?.("a");
        const mark = target?.closest?.(".rd-ann-mark") as HTMLElement | null;
        if (mark) {
          setAnnOpen(true);
          setAnnFocus(mark.dataset.annId || null);
          return;
        }
        if (!link) return;
        const href = link.getAttribute("href") || "";
        if (href.startsWith("/api/reader/doc")) {
          event.preventDefault();
          const url = new URL(href, window.location.origin);
          const n = Number(url.searchParams.get("n"));
          if (Number.isFinite(n) && n > 0) setChapter(n);
          return;
        }
        if (href.startsWith("#")) {
          event.preventDefault();
          let id = href.slice(1);
          try { id = decodeURIComponent(id); } catch { /* keep encoded */ }
          const target = doc.getElementById(id);
          if (!target) return;
          const anchorType = (link.getAttribute("epub:type") || link.getAttribute("type") || "").toLowerCase();
          const targetType = (target.getAttribute("epub:type") || target.getAttribute("type") || "").toLowerCase();
          const isFootnote = anchorType.includes("noteref")
            || Boolean(target.closest('aside, footer, [role="doc-footnote"]'))
            || targetType.includes("footnote")
            || targetType.includes("endnote")
            || (/^page/i.test(id) ? false : /^(fn|fnote|foot|note|endnote|noteref)/i.test(id) || /^\d+(_\d+)?$/.test(id));
          if (isFootnote) {
            for (const mark of Array.from(doc.querySelectorAll(".rd-fnmark"))) mark.classList.remove("rd-fnmark");
            link.classList.add("rd-fnmark");
            const text = (target.innerText || target.textContent || "").trim().slice(0, 8000);
            setFootnote({ text, id });
          } else {
            try { target.scrollIntoView({ block: "center", behavior: "smooth" }); } catch { target.scrollIntoView(); }
          }
          return;
        }
        if (/^https?:\/\//i.test(href)) {
          event.preventDefault();
          window.open(href, "_blank", "noopener,noreferrer");
        }
      });
      doc.addEventListener("mouseup", () => {
        window.setTimeout(() => {
          setSelection(selectionInfo(frameRef.current, blocksRef.current));
        }, 10);
      });
    }
  }, [settings, theme, track?.id]);

  const rebuildBlocks = useCallback(() => {
    blocksRef.current = buildBlockMap(frameRef.current, items);
    if (chapter) applyAnnotations(frameRef.current, anns, blocksRef.current, chapter);
  }, [anns, chapter, items]);

  useEffect(() => {
    applyFrameTheme();
  }, [applyFrameTheme]);

  useEffect(() => {
    if (frameReady) rebuildBlocks();
  }, [frameReady, rebuildBlocks]);

  useEffect(() => {
    if (frameReady && chapter) {
      applyAnnotations(frameRef.current, anns, blocksRef.current, chapter);
    }
  }, [anns, chapter, frameReady]);

  useEffect(() => {
    if (!pendingQuery || !frameReady || chapter == null || chapter !== pendingQuery.ch) return;
    const hits = highlightQuery(frameRef.current, blocksRef.current, pendingQuery.q);
    setChapterHits(hits);
    setHitIndex(0);
    if (hits[0]) focusQueryHit(hits[0]);
    setPendingQuery(null);
  }, [pendingQuery, frameReady, chapter]);

  useEffect(() => {
    if (!annFocus || !frameReady || chapter == null) return;
    const ann = anns.find((item) => item.id === annFocus);
    if (!ann || ann.ch !== chapter) return;
    const found = findQuote(blocksRef.current, ann);
    if (found) {
      try { found.element.scrollIntoView({ block: "center", behavior: "smooth" }); } catch { found.element.scrollIntoView(); }
    }
    setAnnFocus(null);
  }, [annFocus, anns, chapter, frameReady]);

  const handleFrameLoad = useCallback(() => {
    applyFrameTheme();
    blocksRef.current = buildBlockMap(frameRef.current, items);
    if (chapter) applyAnnotations(frameRef.current, anns, blocksRef.current, chapter);
    // Which chapter the loaded document belongs to — the iframe is keyed by
    // its URL, so this only moves forward once the new document is really in.
    loadedChapterRef.current = chapter ?? null;
    setLoadedChapter(chapter ?? null);
    setFrameReady((value) => value + 1);
  }, [anns, applyFrameTheme, chapter, items]);

  const goChapter = useCallback((n: number) => {
    if (!total) return;
    // Don't go past bounds
    const clamped = clamp(n, 1, total);
    if (clamped === chapter) return;
    // A deliberate chapter jump while read-aloud is running keeps reading the
    // new chapter from its first paragraph, instead of going silent.
    const reading = tts.state === "playing" || tts.state === "loading";
    if (reading) autoPlayRef.current = true;
    setChapter(clamped);
    tts.stop();          // silence the old chapter; the intent survives
    // Clear any pending restore so a manual chapter jump starts fresh
    pendingRestoreRef.current = null;
    savedParagraphRef.current = null;
  }, [chapter, total, tts]);

  const turnPage = useCallback((direction: number) => {
    const doc = frameRef.current?.contentDocument;
    const content = doc?.querySelector<HTMLElement>(".rd-content");
    if (!content) {
      // No paged content div; only advance chapter if not at bounds
      if (direction > 0 && (chapter || 1) >= total) { tts.stop(); return; }
      if (direction < 0 && (chapter || 1) <= 1) { tts.stop(); return; }
      goChapter((chapter || 1) + direction);
      return;
    }
    if (settings.mode === "page") {
      // At the last page of the chapter — stop TTS, do not advance chapter
      if (direction > 0 && content.scrollLeft + content.clientWidth >= content.scrollWidth - 2) {
        tts.stop();
        return;
      }
      // At the first page of the chapter going backward — go to previous chapter
      if (direction < 0 && content.scrollLeft <= 2) {
        goChapter((chapter || 1) - 1);
        return;
      }
      content.scrollBy({ left: direction * Math.max(240, content.clientWidth * 0.9), behavior: "smooth" });
    } else {
      // Scroll mode: just advance/retreat chapters
      goChapter((chapter || 1) + direction);
    }
  }, [chapter, goChapter, settings.mode, total, tts]);

  /** Scroll the reading pane itself; vertical arrows are the wheel, not a
   *  chapter jump. The chapter text lives in an iframe, so the browser's own
   *  arrow scrolling never reaches it — it has to be driven from here. Paged
   *  layout scrolls sideways only, so there ↑/↓ keep their old meaning. */
  const scrollReading = useCallback((direction: number) => {
    if (settings.mode === "page") {
      goChapter((chapter || 1) + direction);
      return;
    }
    const win = frameRef.current?.contentWindow;
    const doc = frameRef.current?.contentDocument;
    const view = (doc?.scrollingElement as HTMLElement | null) ?? doc?.documentElement ?? null;
    if (!win || !view) return;
    // A third of the page: one press reads as a scroll, not as a jump.
    const step = Math.max(120, Math.round(view.clientHeight * 0.34));
    win.scrollBy({ top: direction * step, behavior: "smooth" });
  }, [chapter, goChapter, settings.mode]);

  useEffect(() => {
    /**
     * Keyboard shortcuts.
     *
     * Only the two arrows existed, which made the reader the one screen where a
     * keyboard could not do what the buttons do. Space/T/N/"/" are what a
     * reading app is expected to answer, and "?" lists them. ↓/↑ scroll the
     * page (the iframe keeps the focus, so the browser cannot do it for us):
     * a reader pressing an arrow wants to read on, not to leave the chapter.
     */
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      if (!chapter) return;
      switch (event.key) {
        case "ArrowLeft":
          event.preventDefault();
          if (settings.mode === "page") turnPage(-1);
          else goChapter(chapter - 1);
          break;
        case "ArrowRight":
          event.preventDefault();
          if (settings.mode === "page") turnPage(1);
          else goChapter(chapter + 1);
          break;
        case "ArrowUp":
          event.preventDefault();
          scrollReading(-1);
          break;
        case "ArrowDown":
          event.preventDefault();
          scrollReading(1);
          break;
        case " ":
          event.preventDefault();
          tts.toggle();
          break;
        case "t":
        case "T":
          event.preventDefault();
          openPanel("toc");
          break;
        case "/":
          event.preventDefault();
          openPanel("search");
          break;
        case "n":
        case "N":
          event.preventDefault();
          openPanel("annotations");
          break;
        case "?":
          event.preventDefault();
          setShortcutsOpen(true);
          break;
        case "Escape":
          if (tocOpen || searchOpen || ttsOpen || annOpen || settingsOpen) {
            event.preventDefault();
            openPanel(null);
          }
          break;
        default:
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    // The chapter text lives in an iframe: clicking it moves the focus out of
    // this document, and without the second listener every shortcut below
    // would stop answering — ↓ would fall back to the browser's own 40 px
    // nudge instead of one page step.
    const win = frameRef.current?.contentWindow ?? null;
    win?.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      win?.removeEventListener("keydown", onKey);
    };
  }, [annOpen, chapter, frameReady, goChapter, scrollReading, searchOpen, settings.mode, settingsOpen, tocOpen, tts, ttsOpen, turnPage]);

  const filteredChapters = useMemo(() => {
    if (!meta) return [];
    const needle = tocQuery.trim().toLowerCase();
    if (!needle) return meta.chapters;
    return meta.chapters.filter((item) => item.title.toLowerCase().includes(needle));
  }, [meta, tocQuery]);

  // Scroll the TOC list to the current chapter once per open. Doing this in a
  // ref callback re-runs on every render (read-aloud re-renders per paragraph),
  // which yanked the list back and made other chapters impossible to pick while
  // audio was playing. The list only mounts together with the dialog and the
  // chapter array can arrive later, so retry over a few frames — but only mark
  // the open as handled once the jump actually landed.
  const tocListRef = useRef<HTMLDivElement | null>(null);
  const tocScrolledRef = useRef(false);
  useEffect(() => {
    if (!tocOpen) {
      tocScrolledRef.current = false;
      return;
    }
    if (tocScrolledRef.current) return;
    let frame = 0;
    let tries = 0;
    const jump = () => {
      const el = tocListRef.current;
      const active = el?.querySelector<HTMLElement>(`[data-ch="${chapter}"]`);
      if (el && active) {
        const top = active.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop;
        el.scrollTop = Math.max(0, Math.round(top - (el.clientHeight - active.offsetHeight) / 2));
        tocScrolledRef.current = true;
        return;
      }
      if (++tries < 90) frame = requestAnimationFrame(jump);
    };
    jump();
    return () => cancelAnimationFrame(frame);
  }, [tocOpen, chapter, filteredChapters]);

  const runSearch = async () => {
    const q = searchQ.trim();
    if (!q || !path) return;
    setSearchBusy(true);
    setSearchResult(null);
    try {
      if (searchScope === "chapter") {
        const hits = highlightQuery(frameRef.current, blocksRef.current, q);
        setChapterHits(hits);
        setHitIndex(0);
        if (hits[0]) focusQueryHit(hits[0]);
        setSearchResult({
          query: q,
          total: hits.length,
          truncated: false,
          chapters: [],
        });
      } else {
        const result = await searchReaderBook(path, q);
        setSearchResult(result);
        clearQueryMarks(frameRef.current?.contentDocument);
        setChapterHits([]);
      }
    } catch (error) {
      setSearchResult({
        query: q,
        total: 0,
        truncated: false,
        chapters: [],
      });
      setSearchBusy(false);
      toast.error(error instanceof Error ? error.message : t("Tìm kiếm thất bại."));
      return;
    }
    setSearchBusy(false);
  };

  const gotoSearchHit = (ch: number) => {
    const q = searchQ.trim();
    if (!q) return;
    setPendingQuery({ q, ch });
    setSearchOpen(false);
    if (ch !== chapter) goChapter(ch);
  };

  const jumpToAnnotation = (ann: Annotation) => {
    setAnnOpen(false);
    if (ann.id) setAnnFocus(ann.id);
    if (ann.ch !== chapter) goChapter(ann.ch);
  };

  const currentParagraph = useMemo(() => {
    if (tts.currentItem == null) return 0;
    return items.slice(0, tts.currentItem + 1).filter((item) => item.type === "p").length;
  }, [items, tts.currentItem]);
  const totalParagraphs = useMemo(() => items.filter((item) => item.type === "p").length, [items]);
  const cacheJob = cacheStatus.data?.job;
  const cachePercent = cacheJob && cacheJob.chars_total
    ? Math.min(100, Math.round(((cacheJob.chars_done || 0) / cacheJob.chars_total) * 100))
    : 0;
  // Inclusive chapter range for the bulk delete, bounded by the document so a
  // typo cannot point at a chapter that does not exist.
  const rangeLo = clamp(Math.min(cacheRangeFrom ?? chapter ?? 1, cacheRangeTo ?? chapter ?? 1), 1, meta?.total || 1);
  const rangeHi = clamp(Math.max(cacheRangeFrom ?? chapter ?? 1, cacheRangeTo ?? chapter ?? 1), 1, meta?.total || 1);
  const cachedInRange = (chapterCacheQuery.data?.chapters || []).filter(
    (item) => item.n >= rangeLo && item.n <= rangeHi,
  ).length;

  if (!path) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-bg p-6">
        <div className="card max-w-md p-8 text-center">
          <h1 className="text-xl font-bold text-ink">{t("Thiếu đường dẫn sách")}</h1>
          <p className="mt-2 text-sm text-muted">{t("Mở một sách từ thư viện để bắt đầu đọc.")}</p>
          <Link to="/library" className="btn btn-primary mt-5">{t("Mở thư viện")}</Link>
        </div>
      </div>
    );
  }

  if (metaQuery.isLoading) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-bg text-sm text-muted">
        <Loader2 className="mr-2 h-4 w-4 animate-spin text-accent" /> Đang mở sách…
      </div>
    );
  }

  if (metaQuery.isError || !meta) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-bg p-6">
        <div className="card max-w-md p-8">
          <h1 className="text-xl font-bold text-ink">{t("Không mở được sách")}</h1>
          <p className="mt-2 text-sm text-danger">
            {metaQuery.error instanceof Error ? metaQuery.error.message : t("Đường dẫn không hợp lệ.")}
          </p>
          <Link to="/library" className="btn btn-primary mt-5">{t("Về thư viện")}</Link>
        </div>
      </div>
    );
  }

  if (!meta.total) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-bg p-6">
        <div className="card max-w-md p-8 text-center">
          <h1 className="text-xl font-bold text-ink">{t("Sách không có chương")}</h1>
          <p className="mt-2 text-sm text-muted">{t("Không tìm thấy nội dung có thể đọc trong file EPUB này.")}</p>
          <Link to="/library" className="btn btn-primary mt-5">{t("Về thư viện")}</Link>
        </div>
      </div>
    );
  }

  if (chapter === null) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-bg text-sm text-muted">
        <Loader2 className="mr-2 h-4 w-4 animate-spin text-accent" /> Đang mở chương…
      </div>
    );
  }

  return (
    <div ref={readerRef} className="flex h-dvh flex-col overflow-hidden bg-bg">
      <header className="relative z-[100] flex h-14 shrink-0 items-center gap-1 border-b border-line bg-surface/95 px-2 backdrop-blur sm:gap-2 sm:px-4">
        <button
          className="focus-ring flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink"
          onClick={() => navigate("/library")}
          aria-label={t("Về thư viện")}
        >
          <ArrowLeft className="h-5 w-5" />
        </button>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-semibold text-ink">{meta.title}</div>
          <div className="hidden truncate text-xs text-muted sm:block">
            {chapterTitle(meta, chapter)} · {chapter}/{total}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-0.5">
          <button
            className="focus-ring hidden h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink disabled:opacity-35 sm:flex"
            onClick={() => goChapter(chapter - 1)}
            disabled={chapter <= 1}
            aria-label={t("Chương trước")}
          >
            <ChevronLeft className="h-5 w-5" />
          </button>
          <button
            className="focus-ring hidden h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink disabled:opacity-35 sm:flex"
            onClick={() => goChapter(chapter + 1)}
            disabled={chapter >= total}
            aria-label={t("Chương sau")}
          >
            <ChevronRight className="h-5 w-5" />
          </button>
          <button
            className="focus-ring hidden h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink sm:flex"
            onClick={() => openPanel("search")}
            aria-label={t("Tìm trong sách")}
            title={t("Tìm trong sách")}
          >
            <Search className="h-5 w-5" />
          </button>
          <button
            className={cn(
              "focus-ring flex h-10 w-10 items-center justify-center rounded-xl hover:bg-surface-2 hover:text-ink",
              tts.state === "idle" ? "text-muted" : "bg-accent-soft text-accent",
            )}
            onClick={() => openPanel("tts")}
            aria-label={t("Đọc aloud / TTS")}
            title={t("Đọc aloud / TTS")}
          >
            <Headphones className="h-5 w-5" />
          </button>
          <button
            className="focus-ring hidden h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink sm:flex"
            onClick={() => openPanel("annotations")}
            aria-label={t("Ghi chú & đánh dấu")}
            title={t("Ghi chú & đánh dấu")}
          >
            <StickyNote className="h-5 w-5" />
          </button>
          <button
            className="focus-ring hidden h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink sm:flex"
            onClick={() => openPanel("toc")}
            aria-label={t("Mục lục")}
            title={t("Mục lục")}
          >
            <ListTree className="h-5 w-5" />
          </button>
          <button
            className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink"
            onClick={() => openPanel("settings")}
            aria-label={t("Cài đặt đọc")}
            title={t("Cài đặt đọc")}
          >
            <Settings2 className="h-5 w-5" />
          </button>
          <button
            className="focus-ring hidden h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink sm:flex"
            onClick={() => void toggleFullscreen()}
            aria-label={fullscreen ? t("Thoát toàn màn hình") : t("Toàn màn hình")}
            title={fullscreen ? t("Thoát toàn màn hình") : t("Toàn màn hình")}
          >
            {fullscreen ? <Minimize2 className="h-5 w-5" /> : <Maximize2 className="h-5 w-5" />}
          </button>
          <button
            className="focus-ring hidden h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink sm:flex"
            onClick={() => setShortcutsOpen(true)}
            aria-label={t("Phím tắt")}
            title={t("Phím tắt (?)")}
          >
            <Keyboard className="h-5 w-5" />
          </button>
        </div>
      </header>

      <div className="relative z-[100] flex h-12 shrink-0 items-center gap-1 border-b border-line bg-surface/95 px-2 sm:hidden">
        <button
          className="focus-ring flex h-10 w-10 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink disabled:opacity-35"
          onClick={() => goChapter(chapter - 1)}
          disabled={chapter <= 1}
          aria-label={t("Chương trước")}
        >
          <ChevronLeft className="h-5 w-5" />
        </button>
        <div className="min-w-0 flex-1 truncate text-center text-xs text-muted">
          {chapterTitle(meta, chapter)} · {chapter}/{total}
        </div>
        <button
          className="focus-ring flex h-10 w-10 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink disabled:opacity-35"
          onClick={() => goChapter(chapter + 1)}
          disabled={chapter >= total}
          aria-label={t("Chương sau")}
        >
          <ChevronRight className="h-5 w-5" />
        </button>
        <button
          className="focus-ring flex h-10 w-10 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink"
          onClick={() => setMobileMenuOpen(true)}
          aria-label={t("Công cụ")}
          data-testid="reader-more"
        >
          <Ellipsis className="h-5 w-5" />
        </button>
      </div>

      <div className="relative z-0 min-h-0 flex-1">
        <iframe
          ref={frameRef}
          key={docUrl}
          src={docUrl}
          title={`${meta.title} — ${chapterTitle(meta, chapter)}`}
          sandbox="allow-same-origin"
          referrerPolicy="no-referrer"
          onLoad={handleFrameLoad}
          className="h-full w-full border-0 bg-bg"
        />
        <div className="pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-bg to-transparent" />
        {settings.mode === "page" ? (
          <div className={cn(
            "pointer-events-none absolute inset-x-0 z-10 flex justify-between px-3",
            track || tts.state !== "idle" ? "bottom-24" : "bottom-4",
          )}>
            <button className="pointer-events-auto flex h-10 w-10 items-center justify-center rounded-full border border-line bg-surface/90 text-muted shadow-lg backdrop-blur hover:text-ink" onClick={() => turnPage(-1)} aria-label={t("Trang trước")}>
              <ChevronLeft className="h-5 w-5" />
            </button>
            <button className="pointer-events-auto flex h-10 w-10 items-center justify-center rounded-full border border-line bg-surface/90 text-muted shadow-lg backdrop-blur hover:text-ink" onClick={() => turnPage(1)} aria-label="Trang sau">
              <ChevronRight className="h-5 w-5" />
            </button>
          </div>
        ) : null}
      </div>

      {selection ? (
        <div
          className="fixed inset-x-2 z-40 mx-auto max-w-2xl rounded-2xl border border-line bg-surface/98 p-3 shadow-dialog backdrop-blur animate-slide-up"
          // Stack above whatever floats at the bottom (music strip, read-aloud
          // bar): both publish their height, so this never covers them.
          style={{ bottom: "calc(var(--bgm-bar-height, 0px) + var(--tts-bar-height, 0px) + var(--bar-gap, 3px) + 1.5rem + env(safe-area-inset-bottom))" }}
        >
          <div className="flex items-start gap-2">
            <p className="line-clamp-2 min-w-0 flex-1 text-xs leading-5 text-muted">“{selection.quote}”</p>
            {/* Start TTS from selected paragraph */}
            {selection.item != null ? (
              <button
                className="focus-ring flex h-7 shrink-0 items-center justify-center gap-1 rounded-lg bg-accent px-2 text-xs font-semibold text-accent-ink transition-transform hover:scale-105 active:scale-95"
                onClick={() => {
                  tts.stop();
                  tts.speakFrom(selection.item!);
                  clearSelection();
                }}
                aria-label={t("Đọc từ đây")}
              >
                <Play className="h-3.5 w-3.5" /> Đọc từ đây
              </button>
            ) : null}
            <button className="focus-ring flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface-2 hover:text-ink" onClick={clearSelection} aria-label="Bỏ chọn"><X className="h-4 w-4" /></button>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <span className="flex items-center gap-1 text-xs text-faint"><Highlighter className="h-3.5 w-3.5" /> {t("Đánh dấu")}</span>
            {annotationColors.map((color) => (
              <button
                key={color.id}
                type="button"
                className={cn("focus-ring h-7 w-7 rounded-full border-2 border-white/20 shadow", color.className)}
                title={color.label}
                aria-label={`Đánh dấu ${color.label}`}
                onClick={() => createAnn.mutate(color.id)}
                disabled={createAnn.isPending}
              />
            ))}
            <button className="btn btn-ghost min-h-8 px-2 text-xs" type="button" onClick={() => { setLookupOpen(true); lookup.mutate(selection); }} disabled={lookup.isPending}>
              {lookup.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Bot className="h-3.5 w-3.5" />} Hỏi AI
            </button>
            <input
              className="input min-h-8 min-w-36 flex-1 py-1 text-xs"
              value={selectionNote}
              onChange={(event) => setSelectionNote(event.target.value)}
              placeholder={t("Ghi chú (không bắt buộc)…")}
            />
          </div>
          {createAnn.isError ? <p className="mt-2 text-xs text-danger">{createAnn.error instanceof Error ? createAnn.error.message : "Không lưu được đánh dấu."}</p> : null}
        </div>
      ) : null}

      {/* `?ttsdebug=1`: what the player believes, in one line. A report of
          "the highlight runs ahead of the voice" is then answerable with
          numbers (from / currentTime / duration / manifest total / scale). */}
      {tts.debugText ? (
        <div className="pointer-events-none fixed inset-x-3 top-2 z-50 mx-auto max-w-3xl rounded-lg bg-black/80 px-2 py-1 font-mono text-[11px] leading-tight text-white">
          {tts.debugText}
        </div>
      ) : null}

      {tts.state !== "idle" ? (
        <div ref={ttsBarRef} className={cn(
          // Geometry must match MusicPlayer's in-reader branch (inset-x-3 +
          // max-w-3xl) so both floating bars share the same width. The music
          // strip publishes its height; this bar always stacks on top of it
          // (0px when there is no music) plus `--bar-gap`, so the two rounded
          // panels get a seam instead of one shared edge.
          "fixed inset-x-3 z-30 mx-auto flex max-w-3xl items-center gap-2 rounded-2xl border border-line bg-surface/95 p-2 shadow-float backdrop-blur animate-slide-up",
          "bottom-[calc(var(--bgm-bar-height,0px)+0.75rem+var(--bar-gap,3px)+env(safe-area-inset-bottom))]",
        )}>
          <button className="focus-ring flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-accent text-accent-ink" onClick={tts.toggle} aria-label={tts.state === "playing" ? "Tạm dừng đọc" : "Tiếp tục đọc"}>
            {tts.state === "playing" ? <Pause className="h-4 w-4" /> : tts.state === "loading" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="ml-0.5 h-4 w-4" />}
          </button>
          <button className="focus-ring flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" onClick={() => tts.seek(-1)} aria-label={t("Đoạn trước")} title={t("Đoạn trước")}>
            <ChevronLeft className="h-4 w-4" />
          </button>
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs font-medium text-ink">{tts.state === "paused" ? "Đã tạm dừng" : tts.state === "loading" ? "Đang chuẩn bị audio…" : "Đang đọc aloud"}</p>
            <p className="truncate text-xs text-muted">Đoạn {currentParagraph || "…"} / {totalParagraphs || "…"} · {chapterTitle(meta, chapter)}</p>
          </div>
          <button className="focus-ring flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" onClick={() => tts.seek(1)} aria-label={t("Đoạn sau")} title={t("Đoạn sau")}>
            <ChevronRight className="h-4 w-4" />
          </button>
          <button className="focus-ring flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" onClick={tts.stop} aria-label={t("Dừng đọc")}><Square className="h-4 w-4" /></button>
          <button className="focus-ring flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" onClick={() => openPanel("tts")} aria-label={t("Mở điều khiển TTS")}><Headphones className="h-4 w-4" /></button>
        </div>
      ) : null}

      {/* TOC */}
      <ReaderPanel
        open={tocOpen}
        onOpenChange={(open) => { setTocOpen(open); if (open) setTocQuery(""); }}
        modal={false}
        contentClassName="fixed inset-x-0 bottom-0 top-24 z-[110] flex flex-col border-t border-line bg-surface shadow-dialog outline-none sm:inset-x-auto sm:inset-y-auto sm:right-0 sm:top-14 sm:h-[calc(100dvh-3.5rem)] sm:w-[min(92vw,25rem)] sm:border-l sm:border-t-0"
        overlayClassName="fixed inset-x-0 bottom-0 top-24 z-40 bg-black/55 backdrop-blur-sm sm:top-14"
        motion="right"
        drag
      >
            <div className="flex items-center justify-between border-b border-line px-5 py-4">
              <div>
                <Dialog.Title className="text-base font-semibold text-ink">Mục lục</Dialog.Title>
                <Dialog.Description className="mt-0.5 text-xs text-muted">{total} chương · {meta.title}</Dialog.Description>
              </div>
              <Dialog.Close asChild>
                <button className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted transition-colors hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng mục lục")}><X className="h-5 w-5" /></button>
              </Dialog.Close>
            </div>
            <div className="border-b border-line p-4">
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
                <input className="input pl-9" type="search" placeholder={t("Tìm chương…")} value={tocQuery} onChange={(event) => setTocQuery(event.target.value)} autoFocus />
              </div>
              <button className="btn btn-ghost mt-2 w-full justify-start text-xs" onClick={() => openPanel("search")}>
                <Search className="h-3.5 w-3.5" /> Tìm trong toàn bộ sách
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-2" ref={tocListRef}>
              {filteredChapters.length ? (
                <ol className="space-y-0.5">
                  {filteredChapters.map((item) => (
                    <li key={item.n}>
                      <button
                        data-ch={item.n}
                        className={cn(
                          "flex w-full items-start gap-3 rounded-xl px-3 py-2.5 text-left text-sm transition-colors duration-150",
                          item.n === chapter
                            ? "bg-accent-soft font-semibold text-accent"
                            : "text-muted hover:bg-surface-2 hover:text-ink",
                        )}
                        onClick={() => { goChapter(item.n); setTocOpen(false); }}
                      >
                        <span className="mt-0.5 w-8 shrink-0 text-right text-xs tabular-nums text-faint">{item.n}</span>
                        <span className="min-w-0">{item.title || `Chương ${item.n}`}</span>
                      </button>
                    </li>
                  ))}
                </ol>
              ) : <p className="p-6 text-center text-sm text-muted">{t("Không có chương phù hợp.")}</p>}
            </div>
                </ReaderPanel>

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
                      {voice.label || voice.id}{voice.gender ? ` · ${voice.gender}` : ""}{voice.region ? ` · ${voice.region}` : ""}
                    </option>
                  ))}
                </select>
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
                <p className="text-xs text-faint">Đoạn {currentParagraph || "—"} / {totalParagraphs || "—"} · {chapterTitle(meta, chapter)}</p>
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
                  <span className="text-xs text-muted">{cacheStatus.data?.disk ? `${formatBytes(cacheStatus.data.disk.bytes || 0)} · ${cacheStatus.data.disk.files || 0} file` : "—"}</span>
                </div>
                {inspectCache.data ? (
                  <p className="mt-2 text-xs text-muted">Chương {chapter}: {inspectCache.data.cached}/{inspectCache.data.pieces} đoạn đã có cache.</p>
                ) : null}
                <button
                  className="btn btn-ghost mt-3 min-h-8 w-full px-2 text-xs"
                  onClick={() => setShowCachedChapters((value) => !value)}
                >
                  {showCachedChapters ? t("Ẩn chapter đã cache") : t("Xem chapter đã cache")}
                </button>
                {showCachedChapters && chapterCacheQuery.isLoading ? (
                  <p className="mt-2 text-xs text-muted">{t("Đang tải danh sách chapter cache…")}</p>
                ) : null}
                {showCachedChapters && chapterCacheQuery.data?.chapters?.length ? (
                  <div className="mt-3 max-h-52 space-y-1 overflow-y-auto rounded-lg border border-line p-2">
                    {chapterCacheQuery.data.chapters.map((item) => {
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
                            disabled={deleteCacheChapter.isPending}
                            onClick={async () => {
                              const ok = await confirmAction({
                                title: t("Xoá cache TTS của chương {n}?", { n: item.n }),
                                description: t("Audio sẽ được tạo lại khi nghe chương này."),
                                confirmLabel: t("Xoá"),
                                danger: true,
                              });
                              if (ok) deleteCacheChapter.mutate(item.n);
                            }}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                ) : null}
                {showCachedChapters && !chapterCacheQuery.isLoading && chapterCacheQuery.data && !chapterCacheQuery.data.chapters.length ? (
                  <p className="mt-2 text-xs text-muted">{t("Chưa có chapter cache cho voice này.")}</p>
                ) : null}
                {showCachedChapters && chapterCacheQuery.isError ? <p className="mt-2 text-xs text-danger">{t("Không tải được danh sách chapter cache.")}</p> : null}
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
                    <input className="input min-h-8 py-1 text-xs" type="number" min={1} max={999} value={cacheChapters} onChange={(event) => setCacheChapters(clamp(Number(event.target.value) || 1, 1, 999))} />
                  </label>
                  <label className="min-w-20 flex-1 space-y-1" title={t("0 = tự động theo độ dài chương (tối đa 3)")}>
                    <span className="text-xs uppercase tracking-wide text-faint">Số engine</span>
                    <input
                      className="input min-h-8 py-1 text-xs"
                      type="number"
                      min={0}
                      max={4}
                      value={cacheEngines}
                      onChange={(event) => {
                        const next = clamp(Number(event.target.value) || 0, 0, 4);
                        setCacheEngines(next);
                        try { localStorage.setItem("reader.cacheEngines", String(next)); } catch { /* quota */ }
                      }}
                    />
                  </label>
                  <button className="btn btn-secondary min-h-8 px-2 text-xs" onClick={() => startCache.mutate()} disabled={startCache.isPending || cacheJob?.state === "running"}>Pre-render</button>
                  <button className="btn btn-ghost min-h-8 px-2 text-xs" onClick={() => stopCache.mutate()} disabled={cacheJob?.state !== "running"}>Dừng</button>
                  <button className="btn btn-ghost min-h-8 px-2 text-xs text-danger" onClick={async () => {
                    const ok = await confirmAction({
                      title: t("Xoá toàn bộ cache TTS?"),
                      description: t("Mọi chương sẽ phải tạo audio lại từ đầu."),
                      confirmLabel: t("Xoá tất cả"),
                      danger: true,
                    });
                    if (ok) clearCache.mutate();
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
                        max={meta.total}
                        value={rangeLo}
                        onChange={(event) => setCacheRangeFrom(clamp(Number(event.target.value) || 1, 1, meta.total))}
                      />
                    </label>
                    <label className="min-w-16 flex-1 space-y-1">
                      <span className="text-xs uppercase tracking-wide text-faint">{t("Đến chương")}</span>
                      <input
                        className="input min-h-8 py-1 text-xs"
                        type="number"
                        min={1}
                        max={meta.total}
                        value={rangeHi}
                        onChange={(event) => setCacheRangeTo(clamp(Number(event.target.value) || 1, 1, meta.total))}
                      />
                    </label>
                  </div>
                  <p className="mt-1 text-xs text-muted">
                    {showCachedChapters && chapterCacheQuery.data
                      ? t("Trong khoảng: {n} chương đã cache.", { n: cachedInRange })
                      : t("Bật “Xem chapter đã cache” để thấy số chương có audio.")}
                  </p>
                  <button
                    className="btn btn-ghost mt-2 min-h-8 w-full px-2 text-xs text-danger"
                    disabled={deleteCacheRange.isPending}
                    onClick={async () => {
                      const ok = await confirmAction({
                        title: t("Xoá cache TTS chương {from}–{to}?", { from: rangeLo, to: rangeHi }),
                        description: t("Audio của các chương trong khoảng này sẽ được tạo lại khi nghe hoặc pre-render."),
                        confirmLabel: t("Xoá khoảng"),
                        danger: true,
                      });
                      if (ok) deleteCacheRange.mutate({ from: rangeLo, to: rangeHi });
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    {t("Xoá khoảng")}
                  </button>
                  {deleteCacheRange.isError ? (
                    <p className="mt-1 text-xs text-danger">
                      {deleteCacheRange.error instanceof Error ? deleteCacheRange.error.message : "Không xoá được khoảng này."}
                    </p>
                  ) : null}
                </div>
                {cacheJob?.skipped_chapters?.length ? (
                  <p className="mt-2 text-xs text-warning">Bỏ qua {cacheJob.skipped_chapters.length} chương chưa dịch xong: {cacheJob.skipped_chapters.join(", ")}</p>
                ) : null}
                {startCache.isError ? <p className="mt-2 text-xs text-danger">{startCache.error instanceof Error ? startCache.error.message : "Không bắt đầu được cache."}</p> : null}
              </section>

              <section>
                <div className="flex items-center justify-between gap-2">
                  <h3 className="flex items-center gap-2 text-sm font-semibold text-ink"><Music2 className="h-4 w-4 text-accent" /> {t("Nhạc nền")}</h3>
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
                  <div className="mt-2 max-h-36 space-y-1 overflow-y-auto">
                    {tracks.slice(0, 8).map((item) => (
                      <button key={item.id} className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs", item.id === track?.id ? "bg-accent-soft text-accent" : "text-muted hover:bg-surface-2 hover:text-ink")} onClick={() => playTrack(item)}>
                        <Music2 className="h-3.5 w-3.5 shrink-0" /><span className="truncate">{item.title}</span>
                      </button>
                    ))}
                  </div>
                ) : null}
              </section>
            </div>
                </ReaderPanel>

      {/* Search */}
      <ReaderPanel
        open={searchOpen}
        onOpenChange={setSearchOpen}
        modal={false}
        contentClassName="fixed left-1/2 top-24 z-[110] flex max-h-[calc(100dvh-6rem)] w-[calc(100vw-1.5rem)] max-w-2xl -translate-x-1/2 flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-dialog outline-none sm:top-[8vh] sm:max-h-[84dvh]"
        overlayClassName="fixed inset-x-0 bottom-0 top-24 z-40 bg-black/55 backdrop-blur-sm sm:top-14"
        motion="center"
      >
            <div className="flex items-center justify-between border-b border-line px-5 py-4">
              <div><Dialog.Title className="text-base font-semibold text-ink">{t("Tìm trong sách")}</Dialog.Title><Dialog.Description className="mt-0.5 text-xs text-muted">{meta.title}</Dialog.Description></div>
              <Dialog.Close asChild><button className="flex h-9 w-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng")}><X className="h-4 w-4" /></button></Dialog.Close>
            </div>
            <form className="space-y-3 border-b border-line p-4" onSubmit={(event) => { event.preventDefault(); void runSearch(); }}>
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
                <input className="input pl-9" autoFocus type="search" placeholder={t("Nhập từ hoặc câu…")} value={searchQ} onChange={(event) => setSearchQ(event.target.value)} />
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" className={cn("btn min-h-8 px-3 text-xs", searchScope === "book" ? "btn-primary" : "btn-ghost")} onClick={() => setSearchScope("book")}>{t("Toàn sách")}</button>
                <button type="button" className={cn("btn min-h-8 px-3 text-xs", searchScope === "chapter" ? "btn-primary" : "btn-ghost")} onClick={() => setSearchScope("chapter")}>{t("Chương này")}</button>
                <button className="btn btn-secondary ml-auto min-h-8 px-3 text-xs" type="submit" disabled={searchBusy || !searchQ.trim()}>{searchBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null} Tìm</button>
                {chapterHits.length ? <button type="button" className="btn btn-ghost min-h-8 px-2 text-xs" onClick={() => { clearQueryMarks(frameRef.current?.contentDocument); setChapterHits([]); setSearchResult(null); }}>{t("Xoá dấu")}</button> : null}
              </div>
            </form>
            <div className="min-h-0 flex-1 overflow-y-auto p-3">
              {searchScope === "chapter" && chapterHits.length ? (
                <div className="mb-3 flex items-center gap-2 text-xs text-muted">
                  <span>{hitIndex + 1}/{chapterHits.length} kết quả trong chương</span>
                  <button className="btn btn-ghost min-h-7 px-2 text-xs" onClick={() => { const next = (hitIndex - 1 + chapterHits.length) % chapterHits.length; setHitIndex(next); focusQueryHit(chapterHits[next]); }}>{t("Trước")}</button>
                  <button className="btn btn-ghost min-h-7 px-2 text-xs" onClick={() => { const next = (hitIndex + 1) % chapterHits.length; setHitIndex(next); focusQueryHit(chapterHits[next]); }}>Sau</button>
                </div>
              ) : null}
              {searchResult && searchScope === "chapter" ? <p className="p-3 text-sm text-muted">{searchResult.total ? `${searchResult.total} kết quả trong chương.` : "Không tìm thấy."}</p> : null}
              {searchResult && searchScope === "book" ? (
                searchResult.chapters.length ? (
                  <div className="space-y-3">
                    <p className="px-2 text-xs text-faint">{searchResult.total} kết quả{searchResult.truncated ? " (đã giới hạn)" : ""}</p>
                    {searchResult.chapters.map((item) => (
                      <section key={item.n}>
                        <button className="flex w-full items-center gap-2 rounded-lg bg-surface-2 px-3 py-2 text-left text-sm font-medium text-ink hover:bg-surface-3" onClick={() => gotoSearchHit(item.n)}>
                          <span className="text-xs text-faint">{item.n}</span><span className="min-w-0 flex-1 truncate">{item.title}</span><span className="text-xs text-accent">{item.count}</span>
                        </button>
                        <div className="mt-1 space-y-0.5">
                          {item.hits.map((hit) => (
                            <button key={`${item.n}-${hit.off}`} className="line-clamp-2 w-full rounded px-3 py-1.5 text-left text-xs leading-5 text-muted hover:bg-surface-2" onClick={() => gotoSearchHit(item.n)}>{hit.snip}</button>
                          ))}
                        </div>
                      </section>
                    ))}
                  </div>
                ) : <p className="p-3 text-sm text-muted">{t("Không tìm thấy kết quả.")}</p>
              ) : null}
              {!searchResult ? <p className="p-4 text-center text-sm text-muted">{t("Tìm theo từ hoặc câu trong toàn bộ sách hoặc chương hiện tại.")}</p> : null}
            </div>
                </ReaderPanel>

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
              {lookup.data?.engine ? <p className="mt-3 text-xs text-faint">Provider: {lookup.data.engine}</p> : null}
            </div>
                </ReaderPanel>

      {/* Settings */}
      <ReaderPanel
        open={settingsOpen}
        onOpenChange={setSettingsOpen}
        modal={false}
        contentClassName="fixed inset-x-0 bottom-0 top-24 z-[110] flex flex-col border-t border-line bg-surface shadow-dialog outline-none sm:inset-x-auto sm:inset-y-auto sm:right-0 sm:top-14 sm:h-[calc(100dvh-3.5rem)] sm:w-[min(94vw,26rem)] sm:border-l sm:border-t-0"
        overlayClassName="fixed inset-x-0 bottom-0 top-24 z-40 bg-black/55 backdrop-blur-sm sm:top-14"
        motion="right"
        drag
      >
            <div className="flex items-center justify-between border-b border-line px-5 py-4">
              <div><Dialog.Title className="text-base font-semibold text-ink">{t("Cài đặt đọc")}</Dialog.Title><Dialog.Description className="mt-0.5 text-xs text-muted">{t("Chỉ áp dụng cho trình đọc này.")}</Dialog.Description></div>
              <Dialog.Close asChild><button className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng cài đặt")}><X className="h-5 w-5" /></button></Dialog.Close>
            </div>
            <div className="min-h-0 flex-1 space-y-6 overflow-y-auto p-5">
              <section>
                <div className="flex items-center justify-between"><span className="label">{t("Chế độ đọc")}</span><span className="text-xs text-muted">{settings.mode === "page" ? `${settings.columns} cột` : "Cuộn"}</span></div>
                <div className="mt-3 flex gap-2">
                  <button className={cn("btn flex-1", settings.mode === "scroll" ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, mode: "scroll" }))}>Cuộn</button>
                  <button className={cn("btn flex-1", settings.mode === "page" ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, mode: "page" }))}>Trang</button>
                </div>
                {settings.mode === "page" ? (
                  <div className="mt-2 flex gap-2">
                    {[1, 2].map((columns) => <button key={columns} className={cn("btn flex-1 min-h-8 text-xs", settings.columns === columns ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, columns: columns as 1 | 2 }))}>{columns} cột</button>)}
                  </div>
                ) : null}
              </section>

              <section>
                <div className="flex items-center justify-between"><label className="label" htmlFor="reader-size">Cỡ chữ</label><span className="text-xs tabular-nums text-muted">{settings.size}px</span></div>
                <input id="reader-size" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="15" max="32" step="1" value={settings.size} onChange={(event) => setSettings((prev) => ({ ...prev, size: Number(event.target.value) }))} />
              </section>
              <section>
                <div className="flex items-center justify-between"><label className="label" htmlFor="reader-lh">{t("Giãn dòng")}</label><span className="text-xs tabular-nums text-muted">{settings.lh.toFixed(2)}</span></div>
                <input id="reader-lh" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="1.35" max="2.2" step="0.05" value={settings.lh} onChange={(event) => setSettings((prev) => ({ ...prev, lh: Number(event.target.value) }))} />
              </section>
              <section>
                <div className="flex items-center justify-between"><label className="label" htmlFor="reader-width">{t("Độ rộng cột chữ")}</label><span className="text-xs tabular-nums text-muted">{settings.width}px</span></div>
                <input id="reader-width" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="520" max="1120" step="20" value={settings.width} onChange={(event) => setSettings((prev) => ({ ...prev, width: Number(event.target.value) }))} />
              </section>
              <section>
                <div className="flex items-center justify-between"><label className="label" htmlFor="reader-ls">{t("Giãn chữ")}</label><span className="text-xs tabular-nums text-muted">{settings.ls}px</span></div>
                <input id="reader-ls" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="0" max="4" step="0.5" value={settings.ls} onChange={(event) => setSettings((prev) => ({ ...prev, ls: Number(event.target.value) }))} />
              </section>
              <section>
                <div className="flex items-center justify-between"><label className="label" htmlFor="reader-margin">Lề trang</label><span className="text-xs tabular-nums text-muted">{settings.margin}px</span></div>
                <input id="reader-margin" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="8" max="64" step="4" value={settings.margin} onChange={(event) => setSettings((prev) => ({ ...prev, margin: Number(event.target.value) }))} />
              </section>

              <section>
                <span className="label">{t("Khoảng cách đoạn")}</span>
                <div className="mt-3 grid grid-cols-3 gap-2">
                  {[{ value: 0.55, label: "Chặt" }, { value: 0.75, label: "Vừa" }, { value: 1, label: "Rộng" }].map((item) => (
                    <button
                      key={item.value}
                      type="button"
                      className={cn("btn min-h-8 text-xs", Math.abs(settings.gap - item.value) < 0.01 ? "btn-primary" : "btn-secondary")}
                      aria-pressed={Math.abs(settings.gap - item.value) < 0.01}
                      onClick={() => setSettings((prev) => ({ ...prev, gap: item.value }))}
                    >
                      {t(item.label)}
                    </button>
                  ))}
                </div>
              </section>
              <section>
                <span className="label">{t("Thụt đầu dòng")}</span>
                <div className="mt-3 grid grid-cols-2 gap-2">
                  {[{ value: 0, label: "Không" }, { value: 1.5, label: "1,5 chữ" }].map((item) => (
                    <button
                      key={item.value}
                      type="button"
                      className={cn("btn min-h-8 text-xs", settings.indent === item.value ? "btn-primary" : "btn-secondary")}
                      aria-pressed={settings.indent === item.value}
                      onClick={() => setSettings((prev) => ({ ...prev, indent: item.value }))}
                    >
                      {t(item.label)}
                    </button>
                  ))}
                </div>
              </section>

              <section>
                <span className="label">Kiểu chữ</span>
                <div className="mt-3 grid grid-cols-2 gap-2">
                  {[{ id: "serif" as const, label: "Serif", sample: "Aa" }, { id: "sans" as const, label: "Sans", sample: "Aa" }].map((item) => (
                    <button key={item.id} className={cn("focus-ring rounded-xl border px-3 py-3 text-left", settings.family === item.id ? "border-accent bg-accent-soft" : "border-line bg-surface-2")} onClick={() => setSettings((prev) => ({ ...prev, family: item.id }))} aria-pressed={settings.family === item.id}>
                      <span className={cn("text-lg", item.id === "sans" && "font-sans")} style={item.id === "serif" ? { fontFamily: "var(--font-reading)" } : undefined}>{item.sample}</span><span className="ml-2 text-xs text-muted">{item.label}</span>
                    </button>
                  ))}
                </div>
                <label className="mt-3 flex items-center gap-2 text-sm text-muted"><input type="checkbox" className="h-4 w-4 accent-[var(--color-accent)]" checked={settings.overrideFont} onChange={(event) => setSettings((prev) => ({ ...prev, overrideFont: event.target.checked }))} /> {t("Luôn dùng font đã chọn")}</label>
              </section>

              <section>
                <span className="label">{t("Căn chữ")}</span>
                <div className="mt-3 flex gap-2">
                  <button className={cn("btn flex-1", settings.align === "left" ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, align: "left" }))}><AlignLeft className="h-4 w-4" /> {t("Trái")}</button>
                  <button className={cn("btn flex-1", settings.align === "justify" ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, align: "justify" }))}><AlignJustify className="h-4 w-4" /> {t("Đều")}</button>
                </div>
                <label className="mt-3 flex items-center gap-2 text-sm text-muted"><input type="checkbox" className="h-4 w-4 accent-[var(--color-accent)]" checked={settings.breakWords} onChange={(event) => setSettings((prev) => ({ ...prev, breakWords: event.target.checked }))} /> {t("Ngắt từ dài")}</label>
              </section>

              <section>
                <span className="label">{t("Nền trang đọc")}</span>
                <div className="mt-3 grid grid-cols-2 gap-2">
                  {pageThemes.map((item) => (
                    <button key={item.id} className={cn("flex items-center gap-2 rounded-xl border p-2 text-left text-xs transition-colors duration-150", settings.pageTheme === item.id ? "border-accent bg-accent-soft text-accent" : "border-line bg-surface-2 text-muted hover:border-accent/40")} onClick={() => setSettings((prev) => ({ ...prev, pageTheme: item.id }))}>
                      <span className={cn("h-5 w-5 shrink-0 rounded border border-line-strong", item.swatch)} />{item.label}
                    </button>
                  ))}
                </div>
                {settings.pageTheme === "custom" ? (
                  <div className="mt-3 grid grid-cols-2 gap-2">
                    <label className="space-y-1 text-xs text-muted">Nền<input className="input h-9 p-1" type="color" value={settings.customBg} onChange={(event) => setSettings((prev) => ({ ...prev, customBg: event.target.value }))} /></label>
                    <label className="space-y-1 text-muted">Chữ<input className="input h-9 p-1" type="color" value={settings.customFg} onChange={(event) => setSettings((prev) => ({ ...prev, customFg: event.target.value }))} /></label>
                  </div>
                ) : null}
              </section>

              <div className="flex items-center gap-2">
                <button className="btn btn-secondary flex-1" onClick={() => setSettings((prev) => ({ ...prev, size: clamp(prev.size - 1, 15, 32) }))}><Minus className="h-4 w-4" /> Nhỏ</button>
                <button className="btn btn-secondary flex-1" onClick={() => setSettings((prev) => ({ ...prev, size: clamp(prev.size + 1, 15, 32) }))}><Plus className="h-4 w-4" /> Lớn</button>
              </div>
              <button className="btn btn-ghost w-full text-xs" onClick={() => setSettings(defaultSettings)}><RotateCcw className="h-3.5 w-3.5" /> {t("Khôi phục mặc định")}</button>
            </div>
                </ReaderPanel>

      {/*
        The phone toolbar carried seven 32px icons in a 40px strip. Seven
        targets that small are a mis-tap generator, and the strip still could not
        fit TTS and settings. It keeps the two chapter arrows and puts the rest
        in one sheet of full-width rows.
      */}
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
              {[
                ["Space", t("Đọc / tạm dừng")],
                ["← →", t("Trang trước / sau (hoặc chương)")],
                ["↑ ↓", t("Cuộn lên / xuống")],
                ["T", t("Mục lục")],
                ["/", t("Tìm trong sách")],
                ["N", t("Ghi chú & đánh dấu")],
                ["Esc", t("Đóng bảng đang mở")],
                ["?", t("Danh sách phím tắt")],
              ].map(([key, label]) => (
                <div key={key} className="flex items-center justify-between gap-3 py-2">
                  <dt><kbd className="rounded-md border border-line bg-surface-2 px-2 py-0.5 font-mono text-xs text-ink">{key}</kbd></dt>
                  <dd className="text-right text-muted">{label}</dd>
                </div>
              ))}
            </dl>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

    </div>
  );
}
