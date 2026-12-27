/* Pure URL helpers for the offline book downloader: extracting resource
   references out of served chapter HTML / stylesheets and building URLs that
   byte-match what the reader page requests (cache keys are exact strings).
   Dependency-free so node --test can exercise it directly. */

import { apiUrl } from "./apiBase.mjs";

const RES_RX = /\/api\/reader\/res\?[^"'<>\s)]+/g;

/** Chapter document URL — must match ReaderPage's docUrl byte for byte. */
export function docUrl(path, n) {
  return apiUrl(`/api/reader/doc?${new URLSearchParams({ path, n: String(n) }).toString()}`);
}

/** JSON endpoint built like api.ts's readerQuery(path, extra). */
export function readerApiUrl(pathname, path, extra = {}) {
  return apiUrl(`${pathname}?${new URLSearchParams({ path, ...extra }).toString()}`);
}

/** Cover URL built like LibraryPage's coverUrl (encodeURIComponent, not URLSearchParams). */
export function coverUrl(path) {
  return apiUrl(`/api/books/cover?path=${encodeURIComponent(path)}`);
}

/** Attribute/JS escapes inside served HTML: `&amp;` is a plain `&` once parsed. */
export function decodeHtmlUrl(url) {
  return url.replace(/&amp;/g, "&");
}

/** Every /api/reader/res?… reference in a chapter document. */
export function extractResUrls(html) {
  const out = new Set();
  for (const raw of String(html).match(RES_RX) || []) {
    out.add(decodeHtmlUrl(raw));
  }
  return [...out];
}

/** url(...) and @import "…" targets inside a stylesheet. The server rewrites
    these without ?path=, so the browser's request URL differs from the only
    URL the server can answer — both are handled by the downloader. */
export function extractCssResUrls(css) {
  const rx = /url\(\s*['"]?(\/api\/reader\/res\?[^'")\s]+)['"]?\s*\)|@import\s+['"](\/api\/reader\/res\?[^'"]+)['"]/g;
  const out = new Set();
  let match;
  while ((match = rx.exec(css))) {
    out.add(decodeHtmlUrl(match[1] || match[2]));
  }
  return [...out];
}

/** The server answered, and the answer is "there is no such thing": a dangling
    reference inside the book, or a chapter it cannot parse. Everything else
    (the worker's 503 while offline, a login page, a server restarting) says
    nothing about the book, and skipping it marked half a download complete. */
export function isDeadReference(status) {
  return [400, 404, 410, 415, 422].includes(Number(status));
}

/** Append ?path= when the server's CSS rewrite dropped it (res?ref= 400s
    without it). Percent-encoding differences do not matter here: this value is
    only sent to the server, never used as a cache key. */
export function withPath(url, path) {
  if (/[?&]path=/.test(url)) return url;
  return `${url}${url.includes("?") ? "&" : "?"}path=${encodeURIComponent(path)}`;
}

/** Does a cache URL carry this book's path? (any of the three encodings used
    by the server, api.ts and LibraryPage) */
export function urlBelongsToBook(url, path) {
  const match = /[?&]path=([^&]*)/.exec(url);
  if (!match) return false;
  let value = match[1].replace(/\+/g, " ");
  try {
    value = decodeURIComponent(value);
  } catch {
    // keep the raw value
  }
  return value === path;
}
