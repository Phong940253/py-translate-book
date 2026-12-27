import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import { ReaderPanel } from "./ReaderPanel";
import { ArrowLeft, Bot, ChevronDown, ChevronLeft, ChevronRight, Ellipsis, Headphones, Highlighter, Keyboard, Loader2, Maximize2, Minimize2, Pause, Play, Search, Settings2, Square, StickyNote, X } from "lucide-react";
import { createAnnotation, deleteAnnotation, getAnnotations, getReaderChapter, getReaderMeta, getReaderState, lookupReaderText, saveReaderState, updateAnnotation, type Annotation, type ReaderState } from "../../lib/api";
import { cn } from "../../lib/cn";
import { clamp } from "../../lib/num";
import { chapterTitle } from "./chapterTitle";
import { useReadingStats } from "./hooks/useReadingStats";
import { useReaderSync } from "./hooks/useReaderSync";
import { applyScrollRatio, useReaderScroll } from "./hooks/useReaderScroll";
import { useReaderBookmarks, type Bookmark } from "./hooks/useReaderBookmarks";
import { rememberBook } from "../../lib/lastBook";
import { useTheme } from "../../lib/theme";
import { currentTrack, usePlayerStore } from "../music/playerStore";
import { READER_MARK_CSS, applyAnnotations, buildBlockMap, findQuote, selectionInfo, type BlockMap, type Selection } from "./readerDom";
import { SETTINGS_KEY, defaultSettings, loadSettings, pageThemes, type ReaderSettings } from "./settings";
import { useReaderFullscreen } from "./hooks/useReaderFullscreen";
import { restorePlan } from "./hooks/readingPosition.mjs";
import { useReaderTts } from "./useReaderTts";
import { useReaderAnnotations } from "./hooks/useReaderAnnotations";
import { fontStack } from "./fonts.mjs";
import {
  bookEtaSeconds,
  bookPercent,
  chapterMarks,
  effectivePageTheme,
  nextUnreadChapter,
} from "../../lib/readerProgress.mjs";
import { formatReadingDuration, getReadingStats } from "../../lib/readingStats";
import { useReaderShortcuts } from "./hooks/useReaderShortcuts";
import { useReaderSearch } from "./hooks/useReaderSearch";
import { annotationColors } from "./panels/annotationColors";
import { FootnoteSheet } from "./panels/FootnoteSheet";
import { LookupDialog } from "./panels/LookupDialog";
import { MobileMenu } from "./panels/MobileMenu";
import { ReaderHeader } from "./panels/ReaderHeader";
import { NotesPanel } from "./panels/NotesPanel";
import { SearchPanel } from "./panels/SearchPanel";
import { SettingsPanel } from "./panels/SettingsPanel";
import { ShortcutsDialog } from "./panels/ShortcutsDialog";
import { TocPanel } from "./panels/TocPanel";
import { TtsPanel } from "./panels/TtsPanel";
import type { PanelName } from "./panels/PanelName";
import { useOfflineAudio } from "./hooks/useOfflineAudio";
import { useTtsCacheControls } from "./hooks/useTtsCacheControls";
import { apiUrl } from "../../lib/apiBase.mjs";
import { stepChapter } from "./audio/chapterNav.mjs";
import { useServiceFollow } from "./hooks/useServiceFollow";
import { loadDocHtml, withBase, withLocalFonts } from "../../lib/readerDoc.mjs";

import { t } from "../../lib/i18n";
import { useToast } from "../../lib/toast";

/** How far one press of ↑/↓ moves the chapter, in CSS pixels. */
export const READER_SCROLL_STEP = 120;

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
  const selectionTimerRef = useRef(0);
  const bootedRef = useRef(false);
  const goChapterRef = useRef<((n: number) => void) | null>(null);
  const lastRequestedRef = useRef(requestedChapter);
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
  // Re-evaluated every few minutes so an open page crosses the night window
  // without a reload (the tick is cheap; the theme effect is what changes).
  const [nightClock, setNightClock] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNightClock(new Date()), 5 * 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [selectionNote, setSelectionNote] = useState("");
  const [footnote, setFootnote] = useState<{ text: string; id: string } | null>(null);
  const { fullscreen, toggleFullscreen } = useReaderFullscreen();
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

  const metaQuery = useQuery({
    queryKey: ["reader-meta", path],
    queryFn: () => getReaderMeta(path),
    enabled: Boolean(path),
    staleTime: 60_000,
  });
  const chapterQuery = useQuery({
    queryKey: ["reader-chapter", path, chapter],
    queryFn: () => getReaderChapter(path, chapter!),
    enabled: Boolean(path && chapter),
    staleTime: 10 * 60_000,
  });
  const meta = metaQuery.data;
  // The saved paragraph (and the sentence inside it), waiting for its chapter to
  // load. `speak`: the reader was listening when they left, so the voice goes on.
  const pendingItemRef = useRef<{ ch: number; item: number; part: number; speak: boolean } | null>(null);
  const restoredPathRef = useRef("");
  // The saved place inside the chapter (share of the scrollable span), applied
  // once the chapter document has laid out. Without it a reload put the reader
  // back at the top of an 11 000-character chapter.
  const pendingScRef = useRef<{ ch: number; sc: number } | null>(null);
  // Bumped when a saved place arrives after the chapter has already loaded.
  const [restoreTick, setRestoreTick] = useState(0);

  const total = meta?.total ?? 0;
  const items = chapterQuery.data?.items ?? [];

  // autoPlayRef: when set to true the reader will speakFrom(0) after the next chapter finishes loading
  const autoPlayRef = useRef(false);
  // The chapter whose document is actually inside the iframe. Auto-advance
  // must never start speaking into the previous document.
  const loadedChapterRef = useRef<number | null>(null);
  const [loadedChapter, setLoadedChapter] = useState<number | null>(null);
  // The chapter `blocksRef` describes: marks and jumps have nothing to land on
  // before its document *and* its paragraph list are both in.
  const [blocksChapter, setBlocksChapter] = useState<number | null>(null);
  // Hold latest chapter & total in refs so the onEnd callback is always fresh
  const chapterRef = useRef(chapter);
  const totalRef = useRef(total);
  useEffect(() => { chapterRef.current = chapter; }, [chapter]);
  useEffect(() => { totalRef.current = total; }, [total]);

  // One chapter jump used by the auto-advance and by the lock-screen
  // next/previous keys, so both paths stay identical.
  const stopTtsRef = useRef<() => void>(() => undefined);
  const jumpChapter = useCallback((delta: 1 | -1, ended = false) => {
    const ch = chapterRef.current;
    const tot = totalRef.current;
    if (!ch || !tot) return;
    const target = stepChapter(ch, tot, delta);
    // `null` past either end of the book: opening "no chapter" blanked the page.
    if (target == null || target === ch) return;
    // A media key arrives mid-chapter: silence that session, or its own end
    // reports back later and skips one chapter more.
    if (!ended) stopTtsRef.current();
    pendingItemRef.current = null;
    pendingScRef.current = null;
    autoPlayRef.current = true;
    // goChapter is stable (useCallback), but we can't call it here directly
    // because it's declared below. We drive the chapter change via a small event.
    setChapter(target);
  }, []);

  // The service reads on and can cross a chapter boundary while the page
  // watches, so the page follows it (`hooks/useServiceFollow.ts`).
  const { takeFollow } = useServiceFollow({ chapterRef, totalRef, autoPlayRef, setChapter });

  const tts = useReaderTts({
    path,
    chapter,
    total,
    items,
    frameRef,
    blocksRef,
    autoScroll,
    bookTitle: meta?.title,
    author: meta?.author,
    onNextChapter: useCallback(() => jumpChapter(1), [jumpChapter]),
    onPrevChapter: useCallback(() => jumpChapter(-1), [jumpChapter]),
    onEnd: useCallback(() => jumpChapter(1, true), [jumpChapter]),
  });
  stopTtsRef.current = tts.stop;

  useReadingStats({ path, meta, chapter, frameRef, frameReady, playing: tts.state === "playing" });

  // Reading speed and read marks come from the per-chapter stats the reader
  // already keeps; recomputed per chapter, not per render.
  const statsNow = useMemo(() => getReadingStats(), [path, chapter]);
  const marks = useMemo(() => chapterMarks(statsNow, path), [statsNow, path]);
  const continueChapter = useMemo(
    () => nextUnreadChapter(marks, chapter, total),
    [chapter, marks, total],
  );
  const etaBook = useMemo(() => bookEtaSeconds({
    ch: chapter ?? 1,
    total,
    chars: meta?.chars ?? 0,
    chapterChars: chapterQuery.data?.chars,
    stats: statsNow,
    path,
    chapter,
  }), [chapter, chapterQuery.data?.chars, meta?.chars, path, statsNow, total]);

  // The progress bar is written straight into the DOM: the scroll position
  // updates several times a second, and re-rendering a 1000-line page for a
  // 2 px bar would make scrolling stutter.
  const progressRef = useRef<HTMLDivElement>(null);
  const progressMobileRef = useRef<HTMLDivElement>(null);
  const percentRef = useRef<HTMLSpanElement>(null);
  const percentMobileRef = useRef<HTMLSpanElement>(null);
  const progressOf = useCallback((sc: number) => {
    const pct = bookPercent({ ch: chapterRef.current ?? 1, total: totalRef.current, scroll: sc });
    const label = `${pct.toFixed(1)}%`;
    for (const bar of [progressRef.current, progressMobileRef.current]) {
      if (bar) bar.style.transform = `scaleX(${pct / 100})`;
    }
    for (const text of [percentRef.current, percentMobileRef.current]) {
      if (text) text.textContent = label;
    }
  }, []);
  const scroll = useReaderScroll({
    frameRef,
    frameReady,
    chapter,
    mode: settings.mode,
    onScroll: progressOf,
  });

  const { stateQuery } = useReaderSync({
    path,
    chapter,
    setChapter,
    meta,
    settings,
    currentItem: tts.currentItem,
    total,
    autoPlayRef,
    scAnchorRef: scroll.anchorRef,
    scDirtyRef: scroll.dirtyRef,
    blocksRef,
    frameRef,
    frameReady,
    loadedChapterRef,
    currentPart: tts.currentPart,
    listening: tts.state === "playing" || tts.state === "loading",
  });

  useEffect(() => {
    progressOf(scroll.anchorRef.current?.sc ?? 0);
  }, [chapter, progressOf, scroll.anchorRef, total]);

  // Pinned lines ("come back here"), kept apart from highlights: a highlight
  // finds itself again by its text, a bookmark by its position.
  const pins = useReaderBookmarks({
    path,
    chapter,
    items,
    currentItem: tts.currentItem,
    scAnchorRef: scroll.anchorRef,
    frameRef,
    blocksRef,
    mode: settings.mode,
  });
  const bookmarks = useMemo(() => (stateQuery.data?.bookmarks as Bookmark[] | undefined) ?? [], [stateQuery.data]);
  const openBookmark = useCallback((mark: Bookmark) => {
    if (!mark) return;
    goChapterRef.current?.(mark.ch);
    // Restore the place inside the chapter the bookmark was made from, after the
    // jump has been queued (a manual jump clears a pending restore).
    pendingScRef.current = { ch: mark.ch, sc: mark.sc ?? 0 };
  }, []);

  const zoom = useCallback((direction: -1 | 0 | 1) => {
    setSettings((prev) => ({
      ...prev,
      size: direction === 0 ? defaultSettings.size : clamp(prev.size + direction, 15, 32),
    }));
  }, []);

  const cache = useTtsCacheControls({ path, chapter, voice: tts.voice, open: ttsOpen });
  const offlineAudio = useOfflineAudio({
    path,
    name: meta?.title || path.split(/[/\\]/).pop() || "Sách",
    voice: tts.voice,
    chapter,
    chapters: total,
    open: ttsOpen,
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
    } else {
      if (stateQuery.isLoading || bootedRef.current) return;
      bootedRef.current = true;
      setChapter(clamp(Number(stateQuery.data?.pos?.ch) || 1, 1, meta.total));
    }

    // The place *inside* the chapter is restored either way: a "Đọc tiếp" link
    // carries `n=`, so returning to it must not drop the reader at the top of a
    // chapter they had read halfway through.
    if (!stateQuery.data) return;
    const saved = restorePlan(stateQuery.data.pos);
    // The sidecar is polled, and this page writes to it as well: only the first
    // answer is "where I left off". Later ones matter for a chapter the other
    // device moved on to, and somebody listening over there is not a reason to
    // start talking here.
    const opening = restoredPathRef.current !== path;
    restoredPathRef.current = path;
    if (!saved) return;
    if (!opening && [saved.ch, pendingScRef.current?.ch].includes(chapterRef.current ?? 0)) return;
    pendingItemRef.current = saved.item == null
      ? null
      : { ch: saved.ch, item: saved.item, part: saved.part, speak: opening && saved.speak };
    pendingScRef.current = saved.sc != null && saved.sc > 0.004 ? { ch: saved.ch, sc: saved.sc } : null;
    // The document may already be laid out (the URL branch above did not wait
    // for the sidecar), so the restore effects need a nudge to run again.
    setRestoreTick((tick) => tick + 1);
  }, [meta, path, requestedChapter, Boolean(stateQuery.data), stateQuery.data?.pos, stateQuery.isLoading]);

  useEffect(() => {
    if (!meta || !Number.isFinite(requestedChapter) || requestedChapter <= 0) return;
    if (requestedChapter === lastRequestedRef.current) return;
    lastRequestedRef.current = requestedChapter;
    setChapter(clamp(requestedChapter, 1, meta.total));
  }, [meta, requestedChapter]);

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
  //  (b) go back to the saved paragraph, aloud only if the reader was listening
  useEffect(() => {
    if (!frameReady || !chapter) return;
    if (autoPlayRef.current) {
      // Wait for the new chapter's own document *and* items: speaking into
      // the previous document (or an empty item list) leaves the session
      // silent and burns the pending auto-advance.
      if (items.length === 0) return;
      if (loadedChapterRef.current !== chapter) return;
      autoPlayRef.current = false;
      const followed = takeFollow(chapter);
      if (followed != null) {
        void tts.adopt(followed);
        return;
      }
      tts.speakFrom(0);
      return;
    }
    const saved = pendingItemRef.current;
    if (!saved || saved.ch !== chapter || items.length === 0) return;
    if (loadedChapterRef.current !== chapter || blocksChapter !== chapter) return;
    pendingItemRef.current = null;
    if (saved.speak) {
      pendingScRef.current = null;   // the voice scrolls to its own paragraph
      tts.speakFrom(saved.item, saved.part);
      return;
    }
    if (saved.item > 0) tts.setResumePoint(saved.item);
    // Saved without a scroll share (an older version): the paragraph is the place.
    if (saved.item > 0 && !scroll.anchorRef.current?.sc && pendingScRef.current?.ch !== chapter) {
      blocksRef.current.byItem.get(saved.item)?.scrollIntoView({ block: "start", behavior: "instant" });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [frameReady, chapter, items, loadedChapter, blocksChapter, restoreTick]);

  // Put the reader back where they stopped, once the chapter document exists.
  // The saved place is a share of the scrollable span, so it still lands on the
  // same line after a change of type size or window width.
  useEffect(() => {
    if (!frameReady || !chapter || loadedChapter !== chapter) return;
    const pending = pendingScRef.current;
    if (!pending || pending.ch !== chapter) return;
    // Read-aloud restores its own place (the paragraph being read), and two
    // scrolls fighting each other land nowhere.
    if (pendingItemRef.current?.ch === chapter && pendingItemRef.current.speak) return;
    pendingScRef.current = null;
    const frame = frameRef.current;
    applyScrollRatio(frame, settings.mode, pending.sc);
    // Known at once: the scroll event comes a frame later, and a save in between
    // would write "top of the chapter".
    scroll.anchorRef.current = { sc: pending.sc };
    progressOf(pending.sc);
    // The chapter's faces and images arrive after `load` and change the height
    // of everything below them; re-apply while the reader has not moved yet.
    const timer = window.setTimeout(() => {
      if (Math.abs((scroll.anchorRef.current?.sc ?? 0) - pending.sc) > 0.01) return;
      applyScrollRatio(frame, settings.mode, pending.sc);
    }, 400);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [frameReady, chapter, loadedChapter, settings.mode, restoreTick]);

  useEffect(() => {
    // Keep the read-aloud session alive across an automatic chapter change:
    // the previous chapter's audio already ended, and the effect above may
    // have started the next one in the same commit — stopping here silenced
    // it, so the reader went quiet on every chapter boundary.
    if (!autoPlayRef.current) tts.stop();
    setFrameReady(0);
    loadedChapterRef.current = null;
    setLoadedChapter(null);
    setBlocksChapter(null);
    setSelection(null);
    // A search hit or a note in *this* chapter is why the page came here.
    search.reset(false, chapter);
    setAnnFocus((id) => (id && anns.some((ann) => ann.id === id && ann.ch === chapter) ? id : null));
    setFootnote(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chapter]);

  const docUrl = useMemo(() => {
    if (!path || !chapter) return "";
    const params = new URLSearchParams({ path, n: String(chapter) });
    // Absolute when the API lives on another host (the Android build), and the
    // service worker still caches this exact URL for offline reading.
    return apiUrl(`/api/reader/doc?${params.toString()}`);
  }, [path, chapter]);

  /* The chapter is rendered as srcdoc rather than navigated to: a cross-origin
     frame is untouchable (scroll position, keys, selection, highlights), which
     is exactly what the reader does with it. `docOrigin` sends the document's
     own subresources to the API server. */
  const docOrigin = useMemo(() => {
    if (typeof window === "undefined") return "";
    return docUrl.startsWith("http") ? new URL(docUrl).origin : window.location.origin;
  }, [docUrl]);

  const [docHtml, setDocHtml] = useState("");
  useEffect(() => {
    if (!docUrl) {
      setDocHtml("");
      return undefined;
    }
    let cancelled = false;
    setDocHtml("");
    loadDocHtml(docUrl).then((html) => {
      if (cancelled) return;
      // Fonts come from the app itself (see withLocalFonts): the base origin is
      // http on the phone, and an http stylesheet is blocked on the https page.
      const local = typeof window === "undefined" ? "" : window.location.origin;
      setDocHtml(withLocalFonts(withBase(html, docOrigin), local));
    });
    return () => {
      cancelled = true;
    };
  }, [docUrl, docOrigin]);

  const clearSelection = useCallback(() => {
    frameRef.current?.contentWindow?.getSelection()?.removeAllRanges();
    setSelection(null);
    setSelectionNote("");
  }, []);

  const annotations = useReaderAnnotations({
    path,
    chapter,
    frameReady: blocksChapter === chapter ? frameReady : 0,
    blocksRef,
    selection,
    selectionNote,
    clearSelection,
    setLookupOpen,
    closeNotes: useCallback(() => setAnnOpen(false), []),
    goChapterRef,
  });
  const {
    anns,
    createAnn,
    deleteAnn,
    editAnn,
    lookup,
    annFocus,
    setAnnFocus,
    jumpToAnnotation,
  } = annotations;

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
    // A "night" window darkens a light page on its own, but never overrides a
    // page the reader already chose to be dark.
    const themeNow = effectivePageTheme(settings, nightClock);
    const preset = pageThemes.find((item) => item.id === themeNow);
    const bg = themeNow === "custom" ? settings.customBg : preset?.bg || appBg;
    const fg = themeNow === "custom" ? settings.customFg : preset?.fg || appFg;
    const family = fontStack(settings.family);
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
    root.style.setProperty("--rd-warm", String(Math.min(1, Math.max(0, Number(settings.warm) || 0))));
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
    style.textContent = `:root{--rd-bg:${bg};--rd-fg:${fg}} a{color:${accent}} ::selection{background:${accent}55} body.rd-has-player .rd-content{padding-bottom:168px}`
      // Warm light is a multiply layer over the page, not a colour change: the
      // paper tints and the ink does too, which is what a filter does.
      + ` body::after{content:"";position:fixed;inset:0;z-index:2147483000;pointer-events:none;background:rgb(255 176 96);opacity:var(--rd-warm,0);mix-blend-mode:multiply}`;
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
        // Absolute when the API lives on another host (Android build), so match
        // on the path rather than the whole string.
        const url = new URL(href, window.location.origin);
        if (url.pathname.startsWith("/api/reader/doc")) {
          event.preventDefault();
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
      // One handler for every way a selection can be made. A phone's long-press
      // selection (and the drag of its native handles) never fires `mouseup`, so
      // the "Đọc từ đây" bar simply never appeared in the Android app; a debounced
      // `selectionchange` covers touch, keyboard and programmatic selection too.
      const readSelection = () => {
        window.clearTimeout(selectionTimerRef.current);
        selectionTimerRef.current = window.setTimeout(() => {
          if (!frameRef.current?.contentDocument) return;
          setSelection(selectionInfo(frameRef.current, blocksRef.current));
        }, 120);
      };
      doc.addEventListener("mouseup", readSelection);
      doc.addEventListener("touchend", readSelection);
      doc.addEventListener("selectionchange", readSelection);
    }
  }, [settings, theme, track?.id, nightClock]);

  useEffect(() => () => window.clearTimeout(selectionTimerRef.current), []);

  const rebuildBlocks = useCallback(() => {
    blocksRef.current = buildBlockMap(frameRef.current, items);
    if (chapter) applyAnnotations(frameRef.current, anns, blocksRef.current, chapter);
    if (blocksRef.current.byItem.size && loadedChapterRef.current === chapter) setBlocksChapter(chapter);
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

  const handleFrameLoad = useCallback(() => {
    // The frame first loads an empty document, before the chapter's HTML has
    // arrived; taking it for the chapter used up everything waiting for the text.
    if (!frameRef.current?.contentDocument?.body?.hasChildNodes()) return;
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
    pendingItemRef.current = null;
    pendingScRef.current = null;
  }, [chapter, total, tts]);


  goChapterRef.current = goChapter;

  const search = useReaderSearch({
    path,
    chapter,
    frameReady: blocksChapter === chapter ? frameReady : 0,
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
    // A fixed step, not a share of the viewport: a third of a tall window is a
    // jump big enough to lose your place, and the same key should move the same
    // distance on a phone and on a desktop.
    win.scrollBy({ top: direction * READER_SCROLL_STEP, behavior: "smooth" });
  }, [chapter, goChapter, settings.mode]);

  useReaderShortcuts({
    chapter,
    mode: settings.mode,
    frameRef,
    frameReady,
    tts,
    openPanel,
    setShortcutsOpen,
    goChapter,
    turnPage,
    scrollReading,
    onZoom: zoom,
    onBookmark: pins.add,
    anyPanelOpen: tocOpen || searchOpen || ttsOpen || annOpen || settingsOpen,
  });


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
      <ReaderHeader
        bookTitle={meta.title}
        chapterLabel={chapterTitle(meta, chapter)}
        chapter={chapter}
        total={total}
        ttsActive={tts.state !== "idle"}
        fullscreen={fullscreen}
        progressRef={progressRef}
        percentRef={percentRef}
        progressMobileRef={progressMobileRef}
        percentMobileRef={percentMobileRef}
        onBack={() => navigate("/library")}
        onPrev={() => goChapter(chapter - 1)}
        onNext={() => goChapter(chapter + 1)}
        onToc={() => openPanel("toc")}
        onSearch={() => openPanel("search")}
        onTts={() => openPanel("tts")}
        onAnnotations={() => openPanel("annotations")}
        onSettings={() => openPanel("settings")}
        onFullscreen={toggleFullscreen}
        onShortcuts={() => setShortcutsOpen(true)}
        onMenu={() => setMobileMenuOpen(true)}
        menuOpen={mobileMenuOpen}
      />
      <div className="relative z-0 min-h-0 flex-1">
        <iframe
          ref={frameRef}
          key={docUrl}
          srcDoc={docHtml}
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
          style={{ bottom: "calc(var(--bgm-bar-height, 0px) + var(--tts-bar-height, 0px) + var(--bar-gap, 3px) + 1.5rem + var(--safe-bottom, 0px))" }}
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
          "bottom-[calc(var(--bgm-bar-height,0px)+0.75rem+var(--bar-gap,3px)+var(--safe-bottom))]",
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
        marks={marks}
        continueChapter={continueChapter}
        eta={etaBook == null ? null : formatReadingDuration(etaBook)}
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
        offlineAudio={offlineAudio}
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
        bookmarks={bookmarks}
        deleteAnn={deleteAnn}
        editAnn={editAnn}
        jumpToAnnotation={jumpToAnnotation}
        removeBookmark={pins.remove}
        jumpToBookmark={openBookmark}
        chapterTitle={(n) => chapterTitle(meta, n)}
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
        onBookmark={pins.add}
      />

            <ShortcutsDialog
        shortcutsOpen={shortcutsOpen}
        setShortcutsOpen={setShortcutsOpen}
      />

    </div>
  );
}
