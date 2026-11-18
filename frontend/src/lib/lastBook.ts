/* Where the reader remembers the last book. Kept in localStorage so the
   dashboard can offer "continue reading" without another server round-trip. */

const LAST_BOOK_KEY = "v2.lastBook";
const RECENT_BOOKS_KEY = "v2.recentBooks";
const RECENT_BOOK_LIMIT = 30;

export type RecentBook = { path: string; visitedAt: number };

export function rememberBook(path: string) {
  try {
    localStorage.setItem(LAST_BOOK_KEY, path);
    const current = recentBooks().filter((item) => item.path !== path);
    localStorage.setItem(
      RECENT_BOOKS_KEY,
      JSON.stringify([{ path, visitedAt: Date.now() }, ...current].slice(0, RECENT_BOOK_LIMIT)),
    );
  } catch {
    // ignore private mode
  }

}

export function recentBooks(): RecentBook[] {
  try {
    const raw = JSON.parse(localStorage.getItem(RECENT_BOOKS_KEY) || "[]") as unknown;
    if (!Array.isArray(raw)) return [];
    return raw.filter(
      (item): item is RecentBook =>
        Boolean(item)
        && typeof item === "object"
        && typeof (item as RecentBook).path === "string"
        && Number.isFinite((item as RecentBook).visitedAt),
    );
  } catch {
    return [];
  }
}

export function lastBookPath() {
  try {
    return localStorage.getItem(LAST_BOOK_KEY) || "";
  } catch {
    return "";
  }
}

export function readerHref() {
  const path = lastBookPath();
  return path ? `/read?path=${encodeURIComponent(path)}` : "/library";
}
