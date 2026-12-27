/* Loading a chapter document.
   The reader used to navigate its iframe straight at the document URL, which
   only works when the API shares the page's origin. The Android build serves its
   bundle from the app itself and talks to Flask on the LAN computer, and a
   cross-origin iframe cannot be touched at all: no scroll position, no key
   handler, no selection, no highlight. So the document is fetched and rendered
   into the frame as `srcdoc`, which keeps it same-origin with the page, and its
   absolute-path subresources (chapter CSS, images, fonts) are pointed at the
   server with a <base> element. */

import { apiBase, apiUrl } from "./apiBase.mjs";
import { extractCssResUrls, extractResUrls } from "./offlineUrls.mjs";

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

/** Point the document's font URLs at the app's own origin.
 *
 *  <base> sends everything to the API server, which is right for the chapter's
 *  images and its own CSS — they only exist there. Fonts are different: the same
 *  `reader.css` and the same `.woff2` files are shipped inside the app bundle,
 *  and inside the app the page is `https://localhost` while the server is plain
 *  `http://<lan>:5000`. An `http://` stylesheet on an `https://` page is blocked
 *  as mixed content, so the font picker silently did nothing on the phone while
 *  it worked in the browser — the iframe simply had no `@font-face` rules.
 *
 *  In the browser build `localOrigin` equals the server origin, so this is a
 *  no-op rewrite that produces the identical URL. */
export function withLocalFonts(html, localOrigin) {
  const origin = String(localOrigin || "").replace(/\/+$/, "");
  if (!origin) return String(html || "");
  return String(html || "").replace(/(\s(?:href|src)=["'])\/fonts\//gi, `$1${origin}/fonts/`);
}

/** One resource out of the downloaded book, as something a document can embed. */
async function cachedDataUrl(url) {
  const hit = await caches.match(apiUrl(url));
  if (!hit) return null;
  const type = hit.headers.get("content-type") || "application/octet-stream";
  const bytes = new Uint8Array(await hit.arrayBuffer());
  let binary = "";
  // In slices: spreading a whole picture into one call overflows the stack.
  for (let at = 0; at < bytes.length; at += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
  }
  return `data:${type};base64,${btoa(binary)}`;
}

/** Replace every reference `extract` finds with its cached bytes. */
async function embed(text, extract) {
  let out = text;
  for (const url of extract(text)) {
    const data = await cachedDataUrl(url);
    if (!data) continue;
    // Exactly this URL: `…a.png` must not eat the start of `…a.png2`.
    for (const raw of new Set([url, url.replace(/&/g, "&amp;")])) {
      const literal = raw.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      out = out.replace(new RegExp(`${literal}(?=["'\\s)<>]|$)`, "g"), () => data);
    }
  }
  return out;
}

/** The downloaded chapter with its own CSS and pictures inside it.
 *
 *  On the web the service worker answers for them. The Android build talks to
 *  another host, which the worker never sees, so the frame would ask a server
 *  that is not reachable for files sitting in this very cache. Styles become
 *  <style> and pictures data: URLs because that is what the chapter's CSP lets
 *  through. */
export async function inlineCachedResources(html) {
  let out = String(html || "");
  for (const tag of out.match(/<link\b[^>]*>/gi) || []) {
    const [url] = extractResUrls(tag);
    if (!url || !/stylesheet/i.test(tag)) continue;
    const hit = await caches.match(apiUrl(url));
    if (!hit) continue;
    const css = await embed(await hit.text(), extractCssResUrls);
    out = out.replace(tag, () => `<style>${css.replace(/<\/style/gi, "<\\/style")}</style>`);
  }
  return embed(out, extractResUrls);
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
    if (cached) {
      const html = await cached.text();
      return apiBase() ? await inlineCachedResources(html).catch(() => html) : html;
    }
  } catch {
    // no Cache API (private mode) — nothing left to try
  }
  return "";
}
