/**
 * The reading position, shared between devices.
 *
 * The position lives in `<book>.reader.json` on the server, so a phone and a
 * desktop reading the same book write to one file. Two rules make that safe:
 *
 * * a save carries only `pos` and `settings` — the server merges, so a stale
 *   copy on this device cannot revert the other one's progress;
 * * following the other device is **forward only**. Jumping backwards would
 *   undo the page this reader just opened, so a backward move waits for this
 *   device to save next.
 *
 * Polling is what turns the file into actual sync: without it each device only
 * saw the position it had when the page was opened.
 */
import { useCallback, useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { getReaderState, saveReaderState, type ReaderMeta, type ReaderState } from "../../../lib/api";
import { clamp } from "../../../lib/num";
import { t } from "../../../lib/i18n";
import { useToast } from "../../../lib/toast";
import type { ReaderSettings } from "../settings";

export function useReaderSync({
  path,
  chapter,
  setChapter,
  meta,
  settings,
  currentItem,
  total,
  autoPlayRef,
}: {
  path: string;
  chapter: number | null;
  setChapter: (n: number) => void;
  meta?: ReaderMeta;
  settings: ReaderSettings;
  currentItem: number | null;
  total: number;
  autoPlayRef: React.RefObject<boolean>;
}) {
  const toast = useToast();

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

  // --- two-device sync ---------------------------------------------------
  // The state sidecar is shared, so the only missing piece was noticing it: this
  // device polls it (15 s and on focus) and follows the other one forward.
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
      if (currentItem != null) pos.item = currentItem;
      knownPosRef.current = pos;
      // The server merges, so sending only `pos` + `settings` cannot revert
      // anything the other device saved.
      void saveReaderState(path, { pos, settings }).catch(() => undefined);
    }, 300);
    return () => window.clearTimeout(timer);
    // `total` only decides the percentage; re-saving on every chapter is enough.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chapter, path, settings, currentItem]);

  return { stateQuery, applyRemotePosition };
}
