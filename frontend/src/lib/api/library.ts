/**
 * API client — library.
 *
 * Part of the frontend API client; `lib/api` re-exports every module so callers
 * keep importing from `../lib/api`.
 */

import { request } from "./http";

export type LibraryEntry = {
  name: string;
  path: string;
  size_mb: number | null;
  kind: string;
  status: "done" | "partial" | "assumed" | "untranslated";
  label: string;
  /** Chapter progress from the checkpoint file, present for partial outputs. */
  progress?: { chapter: number; total: number; pct: number } | null;
  chapters?: number | null;
  created_at?: number | null;
  modified_at?: number | null;
  /**
   * Reading position *of this file*. The card-level `read` is only the most
   * recently read file of the group, which is why the version picker has to
   * look here: resuming the original at the chapter the translation stopped at
   * is not "continue reading".
   */
  read?: { chapter: number; pct: number; at: number } | null;
  meta?: { title?: string; author?: string; cover?: string };
};

export type LibraryGroup = {
  base_name: string;
  title: string;
  rank: string;
  rank_label: string;
  source: LibraryEntry | null;
  translations: LibraryEntry[];
  entries: LibraryEntry[];
};

export type LibraryPayload = {
  groups: LibraryGroup[];
  stats: Record<string, number>;
  locale: string;
};

export type LibraryCard = {
  book_id: string;
  base_name: string;
  title: string;
  rank: string;
  source: LibraryEntry | null;
  translations: LibraryEntry[];
  entries: LibraryEntry[];
  preferred: LibraryEntry | null;
  audio: { chapters: number; bytes: number };
  read: { chapter: number; pct: number; at: number; path: string } | null;
  duplicate: boolean;
};

export type LibraryFacets = {
  all: number;
  done: number;
  partial: number;
  assumed: number;
  untranslated: number;
  audio: number;
};

export type LibraryItemsPayload = {
  items: LibraryCard[];
  total: number;
  page: number;
  per_page: number;
  pages: number;
  facets: LibraryFacets;
  stats: Record<string, number>;
  scanning: boolean;
  indexing?: boolean;
  locale: string;
};

export type LibraryBookChapter = {
  n: number;
  title: string;
  chars: number;
  audio: { pieces: number; bytes: number } | null;
};

export type LibraryBookDetail = {
  book_id: string;
  title: string;
  base_name: string;
  rank: string;
  entries: LibraryEntry[];
  chapters: LibraryBookChapter[];
  audio: { chapters: number; bytes: number };
  read: LibraryCard["read"];
  jobs: Array<{
    id: string;
    status: string;
    created_at: number | null;
    from_chapter: number | null;
    to_chapter: number | null;
    last_completed: number | null;
    total_chapters: number | null;
    engine: string | null;
    model: string | null;
    error: string | null;
  }>;
};

export type LibraryCollection = { id: number; name: string; count: number };

export type LibrarySearchHit = {
  book_id: string;
  path: string;
  title: string;
  chapter: number;
  chapter_title: string;
  snippet: string;
  hits: number;
};

export type LibrarySearchPayload = {
  query: string;
  state: "unknown" | "running" | "done" | "error";
  scanned: number;
  total: number;
  hits: number;
  error: string | null;
  results: LibrarySearchHit[];
};

export type LibraryQuery = {
  q?: string;
  status?: string;
  sort?: string;
  page?: number;
  perPage?: number;
  collection?: number | null;
  audio?: boolean;
};

export function getLibraryItems(params: LibraryQuery = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.status) search.set("status", params.status);
  if (params.sort) search.set("sort", params.sort);
  if (params.page && params.page > 1) search.set("page", String(params.page));
  if (params.perPage) search.set("per_page", String(params.perPage));
  if (params.collection != null) search.set("collection", String(params.collection));
  if (params.audio) search.set("audio", "1");
  const query = search.toString();
  return request<LibraryItemsPayload>(`/api/library/items${query ? `?${query}` : ""}`);
}

export function scanLibrary() {
  return request<{ started: boolean; state: string }>("/api/library/scan", { method: "POST" });
}

export type ReadingStatsPayload = {
  days: Record<string, number>;
  books: Record<string, { title: string; seconds: number; chapters: number; lastReadAt: number }>;
  devices: number;
  updated: number;
};

export function getReadingStatsRemote() {
  return request<ReadingStatsPayload>("/api/reading/stats");
}

export function syncReadingStats(body: {
  device: string;
  days: Record<string, number>;
  books: Record<string, { title: string; seconds: number; chapters: number; lastReadAt: number }>;
}) {
  return request<ReadingStatsPayload>("/api/reading/sync", { method: "POST", body: JSON.stringify(body) });
}

export function getLibraryStatus() {
  return request<{ scanning: boolean; scanned_at: number; error: string | null; stats: Record<string, number> }>(
    "/api/library/status",
  );
}

export function getContinueReading(limit = 6) {
  return request<{ items: LibraryCard[] }>(`/api/library/continue?limit=${limit}`);
}

export function getLibraryBook(bookId: string) {
  return request<LibraryBookDetail>(`/api/library/books/${encodeURIComponent(bookId)}`);
}

export function getCollections() {
  return request<{ collections: LibraryCollection[] }>("/api/library/collections");
}

export function createCollection(name: string) {
  return request<{ collection: { id: number; name: string }; collections: LibraryCollection[] }>(
    "/api/library/collections",
    { method: "POST", body: JSON.stringify({ name }) },
  );
}

export function deleteCollection(collectionId: number) {
  return request<{ collections: LibraryCollection[] }>(`/api/library/collections/${collectionId}`, {
    method: "DELETE",
  });
}

export function setCollectionBooks(collectionId: number, bookIds: string[], add = true) {
  return request<{ changed: number; collections: LibraryCollection[] }>(
    `/api/library/collections/${collectionId}/books`,
    { method: "POST", body: JSON.stringify({ book_ids: bookIds, add }) },
  );
}

export function searchLibrary(q: string) {
  return request<LibrarySearchPayload>(`/api/library/search?q=${encodeURIComponent(q)}`);
}

export function getLibrary(refresh = false, withChapters = false) {
  const params = new URLSearchParams();
  if (refresh) params.set("refresh", "1");
  if (withChapters) params.set("chapters", "1");
  const query = params.toString();
  return request<LibraryPayload>(`/api/library${query ? `?${query}` : ""}`);
}
