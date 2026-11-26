/**
 * "Download this book's audio to the phone" — the panel's half of the offline
 * packs. The store and the download queue live in `lib/offlineAudio.ts`; this
 * only asks the server what the book costs and keeps one local busy flag.
 */
import { useCallback, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AUDIO_QUALITY,
  AUDIO_QUALITIES,
  audioKey,
} from "../../../lib/offlineAudioUrls.mjs";
import { offlineManifestUrl } from "../../../lib/offlineAudioUrls.mjs";
import {
  cancelAudioDownload,
  downloadBookAudio,
  readOfflineAudioIndex,
  removeBookAudio,
  useOfflineAudioBooks,
  useOfflineAudioProgress,
} from "../../../lib/offlineAudio";

export type OfflineManifest = {
  chapters: Array<{ n: number; bytes: number; ready?: boolean }>;
  total: number;
  bytes: number;
  q: number;
};

export function useOfflineAudio({
  path,
  name,
  voice,
  chapter,
  chapters,
  open,
}: {
  path: string;
  name: string;
  voice: string;
  chapter: number | null;
  chapters: number;
  open: boolean;
}) {
  const [q, setQ] = useState(AUDIO_QUALITY);
  const [rangeLo, setRangeLo] = useState<number | null>(null);
  const [rangeHi, setRangeHi] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const manifest = useQuery({
    queryKey: ["tts-offline-manifest", path, voice, q],
    queryFn: async () => {
      const response = await fetch(offlineManifestUrl(path, voice, q));
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return (await response.json()) as OfflineManifest;
    },
    enabled: open && Boolean(path),
    staleTime: 60_000,
  });

  // `useOfflineAudioBooks` subscribes so the panel re-renders when a chapter
  // lands; the index itself is the source of truth for "already downloaded".
  const books = useOfflineAudioBooks();
  const progress = useOfflineAudioProgress();
  const key = audioKey(path, voice, q);
  const entry = useMemo(() => {
    const stored = books.find((item) => item.key === key) || readOfflineAudioIndex().find((item) => item.key === key);
    return stored || null;
  }, [books, key]);
  const running = progress[key] || null;

  const lo = Math.min(rangeLo ?? chapter ?? 1, rangeHi ?? chapter ?? 1);
  const hi = Math.max(rangeLo ?? chapter ?? 1, rangeHi ?? chapter ?? 1);

  const start = useCallback(
    async (from: number, to: number) => {
      if (!path || busy) return;
      setBusy(true);
      setError("");
      const result = await downloadBookAudio(path, name, {
        voice, q, from, to, chapters,
      });
      setBusy(false);
      if (!result.ok && !result.cancelled) {
        setError(result.error === "incomplete"
          ? "Một số chương chưa render được audio (còn thiếu bản dịch?)."
          : (result.error || "Không tải được audio."));
      }
    },
    [busy, chapters, name, path, q, voice],
  );

  const cancel = useCallback(() => {
    cancelAudioDownload(path);
    setBusy(false);
  }, [path]);

  const remove = useCallback(async () => {
    await removeBookAudio(path, voice, q);
    setError("");
  }, [path, q, voice]);

  return {
    q,
    setQ,
    qualities: AUDIO_QUALITIES,
    manifest: manifest.data || null,
    manifestQuery: manifest,
    entry,
    running,
    busy: busy || Boolean(running),
    error,
    rangeLo,
    rangeHi,
    setRangeLo,
    setRangeHi,
    lo,
    hi,
    start,
    cancel,
    remove,
  };
}
