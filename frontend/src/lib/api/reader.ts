/**
 * API client — reader.
 *
 * Part of the frontend API client; `lib/api` re-exports every module so callers
 * keep importing from `../lib/api`.
 */

import { request } from "./http";

export type ReaderChapterMeta = {
  n: number;
  title: string;
};

export type ReaderMeta = {
  path: string;
  title: string;
  author: string | null;
  language: string | null;
  total: number;
  chars: number;
  chapters: ReaderChapterMeta[];
};

export type ReaderState = {
  pos?: {
    v?: number;
    ch?: number;
    path?: string | null;
    off?: number;
    /** Item (paragraph) index inside the chapter. */
    item?: number;
    /** Share of the chapter's scrollable span the reader is at, 0…1. */
    sc?: number;
    /** Sentence inside `item`, from the read-aloud playhead. */
    part?: number;
    /** Read-aloud was running at the last save: opening the book goes on reading. */
    listening?: boolean;
    pg?: number;
    /** Percentage through the book, written by the reader (chapter based). */
    pct?: number;
  };
  settings?: Record<string, unknown>;
  /** Pinned lines, unioned by id on the server. */
  bookmarks?: Array<{ id: string; ch: number; item?: number; sc?: number; quote?: string; note?: string; at: number }>;
  /** Ids to drop; a list cannot be merged away by omission. */
  unbookmark?: string[];
  [key: string]: unknown;
};

export type ReaderTocNode = {
  title: string;
  n: number | null;
  frag?: string | null;
  children?: ReaderTocNode[];
};

export function readerQuery(path: string, extra: Record<string, string> = {}) {
  const params = new URLSearchParams({ path, ...extra });
  return params.toString();
}

export function getReaderMeta(path: string) {
  return request<ReaderMeta>(`/api/reader/meta?${readerQuery(path)}`);
}

export function getReaderToc(path: string) {
  return request<{ toc: ReaderTocNode[]; landmarks: unknown[]; pages: unknown[] }>(
    `/api/reader/toc?${readerQuery(path)}`,
  );
}

/** `rev` is the sidecar mtime: two devices poll it to notice each other. */

export type ReaderStateSnapshot = ReaderState & { rev?: number };

export function getReaderState(path: string) {
  return request<ReaderStateSnapshot>(`/api/reader/state?${readerQuery(path)}`);
}

/** `leaving`: the page is going away, and a normal request would go with it. */
export function saveReaderState(path: string, state: ReaderState, leaving = false) {
  return request<{ ok?: boolean; rev?: number }>("/api/reader/state", {
    method: "PUT",
    body: JSON.stringify({ path, state }),
    keepalive: leaving,
  });
}

export type Illustration = { name: string; url: string };

export type ReaderChapter = {
  n: number;
  title: string;
  items: Array<{ type: "p" | "img"; text?: string; src?: string }>;
  chars: number;
  prev: number | null;
  next: number | null;
  total: number;
};

export type ReaderSearchHit = {
  query: string;
  total: number;
  truncated: boolean;
  chapters: Array<{
    n: number;
    title: string;
    count: number;
    hits: Array<{ off: number; snip: string }>;
  }>;
};

/** One paragraph of an annotation. A highlight selected across paragraphs is
 *  stored as several parts, because the single `quote` cannot be located again
 *  in the re-rendered chapter. */

export type AnnotationPart = {
  item?: number | null;
  quote: string;
  pre?: string;
  post?: string;
};

export type Annotation = {
  id?: string;
  ch: number;
  item?: number | null;
  quote: string;
  pre?: string;
  post?: string;
  parts?: AnnotationPart[];
  color: "yellow" | "green" | "blue" | "pink";
  note?: string;
  created?: number;
  updated?: number;
};

export function previewBook(path: string, chapter: number, maxChars = 4000) {
  const query = new URLSearchParams({ path, chapter: String(chapter), max_chars: String(maxChars) });
  return request<{ path: string; chapter: number; total: number; shown: number; text: string }>(
    `/api/books/preview?${query.toString()}`,
  );
}

export function getReaderChapter(path: string, n: number) {
  return request<ReaderChapter>(`/api/reader/chapter?${readerQuery(path, { n: String(n) })}`);
}

/**
 * Full-book search. No `max`: the server now returns every occurrence, and the
 * old cap (200 hits, 8 per chapter) hid matches behind "(đã giới hạn)" — on a
 * 900-chapter book a character name has thousands of occurrences and the reader
 * wants all of them. Pass `max` only for a preview.
 */

export function searchReaderBook(path: string, q: string, max?: number) {
  const params: Record<string, string> = { q };
  if (max) params.max = String(max);
  return request<ReaderSearchHit>(`/api/reader/search?${readerQuery(path, params)}`);
}

export function getAnnotations(path: string) {
  return request<{ anns: Annotation[] }>(`/api/reader/annotations?${readerQuery(path)}`);
}

/** The server answers with the stored annotation (it assigns `id`/`created`),
 *  which the reader paints before its list is refetched. */
export function createAnnotation(path: string, ann: Annotation) {
  return request<Annotation>("/api/reader/annotations", {
    method: "POST",
    body: JSON.stringify({ path, ann }),
  });
}

export function updateAnnotation(path: string, ann: Annotation) {
  return request<Annotation>("/api/reader/annotations", {
    method: "PUT",
    body: JSON.stringify({ path, ann }),
  });
}

export function deleteAnnotation(path: string, id: string) {
  // The route deletes by query (path + id); there is no /annotations/<id>.
  return request<void>(`/api/reader/annotations?${readerQuery(path, { id })}`, {
    method: "DELETE",
  });
}

export function lookupReaderText(text: string, ctx = "", refresh = false) {
  return request<{ engine?: string; result?: string; error?: string; cached?: boolean }>(
    "/api/reader/lookup",
    { method: "POST", body: JSON.stringify({ text, ctx, refresh }) },
  );
}
