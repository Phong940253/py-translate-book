/**
 * Highlights and notes: the list, the three mutations, and jumping to a mark.
 *
 * Rendering them is the iframe's job (`readerDom.applyAnnotations`); this hook
 * only owns the data and the "scroll to this highlight" request. `annFocus` is a
 * one-shot request, not a selection: it is set when a note is clicked and cleared
 * once the mark has been scrolled to, so re-rendering a chapter later does not
 * jump the reader somewhere they did not ask to go.
 */
import { useCallback, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createAnnotation,
  deleteAnnotation,
  getAnnotations,
  lookupReaderText,
  updateAnnotation,
  type Annotation,
} from "../../../lib/api";
import { t } from "../../../lib/i18n";
import { findQuote, type BlockMap, type Selection } from "../readerDom";

export function useReaderAnnotations({
  path,
  chapter,
  frameReady,
  blocksRef,
  selection,
  selectionNote,
  clearSelection,
  setLookupOpen,
  closeNotes,
  goChapterRef,
}: {
  path: string;
  chapter: number | null;
  frameReady: number;
  blocksRef: React.RefObject<BlockMap>;
  selection: Selection | null;
  selectionNote: string;
  clearSelection: () => void;
  setLookupOpen: (open: boolean) => void;
  closeNotes: () => void;
  /** Set by the page after `goChapter` exists; a ref keeps hook order simple. */
  goChapterRef: React.RefObject<((n: number) => void) | null>;
}) {
  const queryClient = useQueryClient();
  const [annFocus, setAnnFocus] = useState<string | null>(null);

  const annotationsQuery = useQuery({
    queryKey: ["reader-annotations", path],
    queryFn: () => getAnnotations(path),
    enabled: Boolean(path),
  });
  const anns = annotationsQuery.data?.anns ?? [];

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
    onSuccess: async (ann) => {
      // Paint it now, from the server's own answer, and refetch in the
      // background. Waiting for the round trip left the highlight invisible for
      // as long as the LAN took — on a phone that reads as "the highlight did
      // not work", and a failed refetch lost it entirely.
      if (ann?.id) {
        const saved: Annotation = ann;
        queryClient.setQueryData<{ anns: Annotation[] }>(["reader-annotations", path], (old) => ({
          anns: [...(old?.anns ?? []).filter((item) => item.id !== saved.id), saved],
        }));
      }
      clearSelection();
      await queryClient.invalidateQueries({ queryKey: ["reader-annotations", path] });
    },
  });
  const deleteAnn = useMutation({
    mutationFn: (id: string) => deleteAnnotation(path, id),
    onSuccess: (_result, id) => {
      // Same reason: the band has to leave the page immediately.
      queryClient.setQueryData<{ anns: Annotation[] }>(["reader-annotations", path], (old) => ({
        anns: (old?.anns ?? []).filter((item) => item.id !== id),
      }));
      void queryClient.invalidateQueries({ queryKey: ["reader-annotations", path] });
    },
  });
  const editAnn = useMutation({
    mutationFn: (ann: Annotation) => updateAnnotation(path, ann),
    onSuccess: (ann) => {
      if (!ann?.id) return;
      const saved: Annotation = ann;
      queryClient.setQueryData<{ anns: Annotation[] }>(["reader-annotations", path], (old) => ({
        anns: (old?.anns ?? []).map((item) => (item.id === saved.id ? saved : item)),
      }));
      void queryClient.invalidateQueries({ queryKey: ["reader-annotations", path] });
    },
  });
  const lookup = useMutation({
    // `refresh` asks the server to skip its answer cache (the "Tra lại" button).
    mutationFn: (selected: Selection & { refresh?: boolean }) =>
      lookupReaderText(
        selected.quote,
        `${selected.pre} ${selected.quote} ${selected.post}`.trim(),
        Boolean(selected.refresh),
      ),
    onSuccess: () => setLookupOpen(true),
    onError: () => setLookupOpen(true),
  });

  const jump = useCallback((ann: Annotation) => {
    closeNotes();
    if (ann.id) setAnnFocus(ann.id);
    if (ann.ch !== chapter) goChapterRef.current?.(ann.ch);
  }, [chapter, closeNotes, goChapterRef]);

  useEffect(() => {
    if (!annFocus || !frameReady || chapter == null) return;
    const ann = anns.find((item) => item.id === annFocus);
    if (!ann || ann.ch !== chapter) return;
    const found = findQuote(blocksRef.current, ann);
    if (found) {
      try { found.element.scrollIntoView({ block: "center", behavior: "smooth" }); } catch { found.element.scrollIntoView(); }
    }
    setAnnFocus(null);
  }, [annFocus, anns, blocksRef, chapter, frameReady]);

  return { anns, createAnn, deleteAnn, editAnn, lookup, annFocus, setAnnFocus, jumpToAnnotation: jump };
}
