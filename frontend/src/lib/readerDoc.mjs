/* Loading a chapter document.
   The reader used to navigate its iframe straight at the document URL, which
   only works when the API shares the page's origin. The Android build serves its
   bundle from the app itself and talks to Flask on the LAN computer, and a
   cross-origin iframe cannot be touched at all: no scroll position, no key
   handler, no selection, no highlight. So the document is fetched and rendered
   into the frame as `srcdoc`, which keeps it same-origin with the page, and its
   absolute-path subresources (chapter CSS, images, fonts) are pointed at the
   server with a <base> element. */

/** Insert <base href> so the document's own absolute-path URLs (chapter CSS,
    images, fonts) reach the API server. No origin — the same-origin build —
    leaves the HTML untouched. */
export function withBase(html, origin) {
  const text = String(html || "");
  if (!origin || /<base[\s>]/i.test(text)) return text;
  const base = `<base href="${String(origin).replace(/\/+$/, "")}/">`;
  if (/<head[^>]*>/i.test(text)) return text.replace(/<head[^>]*>/i, (tag) => tag + base);
  return base + text;
}

/** The document itself, or the copy a "tải về offline" run left in the cache.
    Never throws: an empty string renders an empty chapter, not a broken reader. */
export async function loadDocHtml(url) {
  try {
    const response = await fetch(url, { credentials: "same-origin" });
    if (response.ok) return await response.text();
  } catch {
    // offline / server unreachable: fall through to the downloaded copy
  }
  try {
    const cached = await caches.match(url);
    if (cached) return await cached.text();
  } catch {
    // no Cache API (private mode) — nothing left to try
  }
  return "";
}
