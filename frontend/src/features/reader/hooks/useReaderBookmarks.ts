/**
 * Bookmarks: "come back to this line", which is not the same thing as a
 * highlight ("this passage is worth marking").
 *
 * A highlight finds its place again by its text, so it cannot be an empty
 * quote; a bookmark has no text of its own and points at a position. Storing it
 * as an annotation with an empty quote would break the `parts[]` the annotation
 * layer relies on, so bookmarks live in their own list in the reader sidecar.
 *
 * The list merges by id on the server (two devices each know only their own
 * copy) and removal is an explicit `unbookmark` request — see
 * `webui/reader_state.merge_bookmarks`.
 */
import { useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { saveReaderState } from "../../../lib/api";
import { t } from "../../../lib/i18n";
import { useToast } from "../../../lib/toast";
import type { BlockMap } from "../readerDom";
import { itemAtScroll } from "./useReaderScroll";

export type Bookmark = {
  id: string;
  ch: number;
  item?: number;
  /** Share of the chapter's scrollable span, so it still lands after reflow. */
  sc?: number;
  quote?: string;
  note?: string;
  at: number;
};

export function useReaderBookmarks({
  path,
  chapter,
  items,
  currentItem,
  scAnchorRef,
  frameRef,
  blocksRef,
  mode,
}: {
  path: string;
  chapter: number | null;
  items: Array<{ type: string; text?: string }>;
  currentItem: number | null;
  scAnchorRef: React.RefObject<{ sc: number }>;
  frameRef: React.RefObject<HTMLIFrameElement | null>;
  blocksRef: React.RefObject<BlockMap>;
  mode: "scroll" | "page";
}) {
  const queryClient = useQueryClient();
  const toast = useToast();

  const refresh = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["reader-state", path] });
  }, [path, queryClient]);

  const add = useCallback(() => {
    if (!path || !chapter) return;
    // The paragraph being read aloud, or the one at the top of the screen.
    const item = currentItem ?? itemAtScroll(frameRef.current?.contentDocument, blocksRef.current, mode);
    const text = item != null ? (items[item]?.text || "").trim() : "";
    const bookmark: Bookmark = {
      id: globalThis.crypto?.randomUUID?.() || `${chapter}-${Date.now()}`,
      ch: chapter,
      at: Date.now(),
      sc: Math.round((scAnchorRef.current?.sc ?? 0) * 1000) / 1000,
    };
    if (item != null) bookmark.item = item;
    if (text) bookmark.quote = text.slice(0, 160);
    void saveReaderState(path, { bookmarks: [bookmark] })
      .then(() => {
        refresh();
        toast.info(t("Đã ghim chương {n}", { n: chapter }));
      })
      .catch(() => toast.error(t("Không ghim được.")));
  }, [blocksRef, chapter, currentItem, frameRef, items, mode, path, refresh, scAnchorRef, toast]);

  const remove = useCallback((id: string) => {
    if (!path) return;
    void saveReaderState(path, { unbookmark: [id] })
      .then(refresh)
      .catch(() => toast.error(t("Không bỏ ghim được.")));
  }, [path, refresh, toast]);

  return { add, remove };
}
