/**
 * The library's URL state and its four queries.
 *
 * Filters live in the URL: a filtered library can be bookmarked, shared and
 * survives the back button, which is what people expect from a search page. The
 * text box is a draft that debounces into the URL after 250 ms, so a fast typist
 * issues one query instead of one per keystroke.
 */
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import {
  getCollections,
  getContinueReading,
  getLibraryItems,
  getLibraryStatus,
  previewBook,
} from "../../lib/api";

/** The four orders the grid can show. */
export type LibrarySort = "added" | "name" | "chapters" | "edited" | "read";

const PAGE_SIZE = 24;
/** A phone shows one card per row, so 24 cards is ~5 600 px of scrolling before
 *  the pager. Twelve keeps the same page in reach without changing the desktop
 *  grid at all. */
const PAGE_SIZE_PHONE = 12;

function usePhoneLayout() {
  const [phone, setPhone] = useState(() => (typeof window === "undefined" ? false : window.innerWidth < 640));
  useEffect(() => {
    const media = window.matchMedia("(max-width: 639px)");
    const update = () => setPhone(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return phone;
}

export function useLibraryQuery({ preview }: { preview: { path: string; chapter: number } | null }) {
  const [params, setParams] = useSearchParams();
  const query = params.get("q") ?? "";
  const status = params.get("status") ?? "all";
  const sort = (params.get("sort") as LibrarySort) || "added";
  const page = Math.max(1, Number(params.get("page") || 1));
  const collection = params.get("collection");

  const [searchDraft, setSearchDraft] = useState(query);

  const update = (next: Record<string, string | number | null>) => {
    // From the URL as it is *now*: the search box calls this 250 ms later, and
    // the parameters it closed over would undo a filter picked in between.
    const merged = new URLSearchParams(window.location.search);
    for (const [key, value] of Object.entries(next)) {
      if (value === null || value === "" || value === "all" || (key === "page" && Number(value) === 1)) {
        merged.delete(key);
      } else {
        merged.set(key, String(value));
      }
    }
    setParams(merged, { replace: true });
  };

  useEffect(() => {
    setSearchDraft(query);
  }, [query]);

  useEffect(() => {
    if (searchDraft === query) return;
    const timer = window.setTimeout(() => update({ q: searchDraft, page: 1 }), 250);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchDraft]);

  const phone = usePhoneLayout();
  const itemsParams = useMemo(
    () => ({
      q: query,
      status: status === "all" ? "" : status,
      sort,
      page,
      perPage: phone ? PAGE_SIZE_PHONE : PAGE_SIZE,
      collection: collection ? Number(collection) : null,
    }),
    [collection, page, phone, query, sort, status],
  );


  const library = useQuery({
    queryKey: ["library-items", itemsParams],
    queryFn: () => getLibraryItems(itemsParams),
    // While the index is being built the list is empty: poll until it is not.
    refetchInterval: (result) =>
      result.state.data?.indexing || result.state.data?.scanning ? 2000 : false,
  });

  // Switching between the two page sizes can leave the URL on a page that no
  // longer exists; fall back to the last real page instead of an empty grid.
  useEffect(() => {
    const pages = library.data?.pages;
    if (pages && page > pages) update({ page: pages });
  }, [library.data?.pages, page]);

  const continueShelf = useQuery({
    queryKey: ["library-continue"],
    queryFn: () => getContinueReading(6),
    // The shelf is a reading position, and reading happens on another device
    // too — a minute-old shelf is wrong often enough to notice.
    staleTime: 15_000,
    refetchInterval: 30_000,
  });

  const collections = useQuery({
    queryKey: ["library-collections"],
    queryFn: getCollections,
  });

  const scanStatus = useQuery({
    queryKey: ["library-status"],
    queryFn: getLibraryStatus,
    refetchInterval: (result) => (result.state.data?.scanning ? 2000 : false),
  });

  const previewQuery = useQuery({
    queryKey: ["preview", preview?.path, preview?.chapter],
    queryFn: () => previewBook(preview!.path, preview!.chapter),
    enabled: Boolean(preview),
    staleTime: 60_000,
  });

  return {
    query, status, sort, page, collection, update, searchDraft, setSearchDraft,
    library, continueShelf, collections, scanStatus, previewQuery, itemsParams,
  };
}
