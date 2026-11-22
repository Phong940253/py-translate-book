/**
 * The TTS cache panel's state: what is cached, what to pre-render, and deleting.
 *
 * These eight pieces of state only exist while the read-aloud panel is open, and
 * every mutation here prunes the known chapter list *locally* instead of
 * refetching it: rebuilding that listing walks the whole TTS store on the server
 * (~4 s on a large cache), which is what made the delete button feel stuck.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  clearTtsCache,
  deleteTtsCacheChapter,
  deleteTtsCacheRange,
  getTtsCacheStatus,
  inspectTtsCache,
  inspectTtsCacheChapters,
  startTtsCache,
  stopTtsCache,
  type TtsChapterCacheStatus,
} from "../../../lib/api";

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

export function useTtsCacheControls({
  path,
  chapter,
  voice,
  open,
}: {
  path: string;
  chapter: number | null;
  voice: string;
  open: boolean;
}) {
  const queryClient = useQueryClient();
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

  const cacheStatus = useQuery({
    queryKey: ["tts-cache-status"],
    queryFn: getTtsCacheStatus,
    enabled: open,
    refetchInterval: (query) => (query.state.data?.job?.state === "running" ? 1500 : false),
  });
  const inspectCache = useQuery({
    queryKey: ["tts-cache-inspect", path, chapter, voice],
    queryFn: () => inspectTtsCache(path, chapter!, voice),
    enabled: open && Boolean(path && chapter),
    staleTime: 10_000,
  });
  const chapterCacheQuery = useQuery({
    queryKey: ["tts-cache-chapters", path, voice],
    queryFn: () => inspectTtsCacheChapters(path, voice),
    enabled: open && showCachedChapters && Boolean(path),
    staleTime: 10_000,
    refetchInterval: (query) => (query.state.data?.job?.state === "running" ? 5_000 : false),
  });

  const startCache = useMutation({
    mutationFn: () => startTtsCache(path, chapter!, cacheChapters, voice, cacheEngines),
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
    mutationFn: (ch: number) => deleteTtsCacheChapter(path, ch, voice),
    onSuccess: (_data, ch) => {
      // Drop the row from the cached list instead of refetching it.
      queryClient.setQueryData<{ voice: string; chapters: TtsChapterCacheStatus[] }>(
        ["tts-cache-chapters", path, voice],
        (prev) => (prev ? { ...prev, chapters: prev.chapters.filter((item) => item.n !== ch) } : prev),
      );
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-status"] });
      void queryClient.invalidateQueries({ queryKey: ["tts-cache-inspect"] });
    },
  });
  const deleteCacheRange = useMutation({
    mutationFn: (range: { from: number; to: number }) =>
      deleteTtsCacheRange(path, range.from, range.to, voice),
    onSuccess: (_data, range) => {
      // Same reasoning as the single-chapter delete: prune the known list
      // locally (a refetch rebuilds the whole listing on the server).
      queryClient.setQueryData<{ voice: string; chapters: TtsChapterCacheStatus[] }>(
        ["tts-cache-chapters", path, voice],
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

  return {
    cacheChapters,
    setCacheChapters,
    cacheEngines,
    setCacheEngines,
    showCachedChapters,
    setShowCachedChapters,
    cacheRangeFrom,
    setCacheRangeFrom,
    cacheRangeTo,
    setCacheRangeTo,
    cacheStatus,
    inspectCache,
    chapterCacheQuery,
    startCache,
    stopCache,
    deleteCacheChapter,
    deleteCacheRange,
    clearCache,
  };
}
