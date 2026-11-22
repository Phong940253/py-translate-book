import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import { ReaderPanel } from "./ReaderPanel";
import { ArrowLeft, Bot, ChevronLeft, ChevronRight, Ellipsis, Headphones, Highlighter, Keyboard, ListTree, Loader2, Maximize2, Minimize2, Pause, Play, Search, Settings2, Square, StickyNote, X } from "lucide-react";
import { createAnnotation, deleteAnnotation, getAnnotations, getReaderChapter, getReaderMeta, getReaderState, lookupReaderText, saveReaderState, updateAnnotation, type Annotation, type ReaderState } from "../../lib/api";
import { cn } from "../../lib/cn";
import { clamp } from "../../lib/num";
import { chapterTitle } from "./chapterTitle";
import { rememberBook } from "../../lib/lastBook";
import { markChapterRead, markChapterVisit, recordReading, startReadingSession } from "../../lib/readingStats";
import { useTheme } from "../../lib/theme";
import { currentTrack, usePlayerStore } from "../music/playerStore";
import { READER_MARK_CSS, applyAnnotations, buildBlockMap, findQuote, selectionInfo, type BlockMap, type Selection } from "./readerDom";
import { SETTINGS_KEY, defaultSettings, loadSettings, pageThemes, type ReaderSettings } from "./settings";
import { useReaderTts } from "./useReaderTts";
import { useReaderSearch } from "./hooks/useReaderSearch";
import { annotationColors } from "./panels/annotationColors";
import { FootnoteSheet } from "./panels/FootnoteSheet";
import { LookupDialog } from "./panels/LookupDialog";
import { MobileMenu } from "./panels/MobileMenu";
import { NotesPanel } from "./panels/NotesPanel";
import { SearchPanel } from "./panels/SearchPanel";
import { SettingsPanel } from "./panels/SettingsPanel";
import { ShortcutsDialog } from "./panels/ShortcutsDialog";
import { TocPanel } from "./panels/TocPanel";
import { TtsPanel } from "./panels/TtsPanel";
import type { PanelName } from "./panels/PanelName";
import { useTtsCacheControls } from "./hooks/useTtsCacheControls";
import { t } from "../../lib/i18n";
import { useToast } from "../../lib/toast";export function ReaderPage() {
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

  const cache = useTtsCacheControls({ path, chapter, voice: tts.voice, open: ttsOpen });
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
    search.reset();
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

  const search = useReaderSearch({
    path,
    chapter,
    frameReady,
    frameRef,
    blocksRef,
    goChapter,
    closePanel: useCallback(() => setSearchOpen(false), []),
  });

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
      <TocPanel
        tocOpen={tocOpen}
        setTocOpen={setTocOpen}
        tocQuery={tocQuery}
        setTocQuery={setTocQuery}
        tocListRef={tocListRef}
        filteredChapters={filteredChapters}
        chapter={chapter}
        goChapter={goChapter}
        total={total}
        meta={meta}
        openPanel={openPanel}
        search={search}
      />

      {/* Footnote popup (same affordance as the v1 reader) */}
      <FootnoteSheet
        footnote={footnote}
        closeFootnote={closeFootnote}
      />

      {/* TTS / music panel */}
      <TtsPanel
        ttsOpen={ttsOpen}
        setTtsOpen={setTtsOpen}
        chapter={chapter}
        setChapter={setChapter}
        currentParagraph={currentParagraph}
        totalParagraphs={totalParagraphs}
        autoScroll={autoScroll}
        setAutoScroll={setAutoScroll}
        cache={cache}
        tts={tts}
        total={total}
        meta={meta}
        track={track}
        tracks={tracks}
        playTrack={playTrack}
        musicPlaying={musicPlaying}
        toggleMusic={toggleMusic}
        backgroundMode={backgroundMode}
        toggleBackgroundMode={toggleBackgroundMode}
      />

      {/* Search */}
      <SearchPanel
        searchOpen={searchOpen}
        setSearchOpen={setSearchOpen}
        chapter={chapter}
        frameRef={frameRef}
        meta={meta}
        search={search}
      />

      {/* Annotations */}
      <NotesPanel
        annOpen={annOpen}
        setAnnOpen={setAnnOpen}
        anns={anns}
        deleteAnn={deleteAnn}
        editAnn={editAnn}
        jumpToAnnotation={jumpToAnnotation}
      />

      {/* Lookup */}
      <LookupDialog
        lookupOpen={lookupOpen}
        setLookupOpen={setLookupOpen}
        selection={selection}
        lookup={lookup}
      />

      {/* Settings */}
      <SettingsPanel
        settingsOpen={settingsOpen}
        setSettingsOpen={setSettingsOpen}
        settings={settings}
        setSettings={setSettings}
        defaultSettings={defaultSettings}
        pageThemes={pageThemes}
      />

      {/*
        The phone toolbar carried seven 32px icons in a 40px strip. Seven
        targets that small are a mis-tap generator, and the strip still could not
        fit TTS and settings. It keeps the two chapter arrows and puts the rest
        in one sheet of full-width rows.
      */}
            <MobileMenu
        mobileMenuOpen={mobileMenuOpen}
        setMobileMenuOpen={setMobileMenuOpen}
        setShortcutsOpen={setShortcutsOpen}
        openPanel={openPanel}
        fullscreen={fullscreen}
        toggleFullscreen={toggleFullscreen}
        settings={settings}
        search={search}
      />

            <ShortcutsDialog
        shortcutsOpen={shortcutsOpen}
        setShortcutsOpen={setShortcutsOpen}
      />

    </div>
  );
}
