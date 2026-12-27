/* WebUI PWA: offline shell, visited chapters and downloaded books.
   Served from / with scope /, so the whole app — including the reader iframe
   document and its res? subresources — is under the worker's control.

   - build assets      -> cache-first (Vite filenames are content-hashed)
   - reader/library    -> stale-while-revalidate, offline copy from the book cache
   - doc/chapter/state/ann -> network first: they must be current while online
                          and fall back to the downloaded book when offline
   - state writes      -> network; a failed save is merged into the cached state
                          (so the next GET resumes there) and queued in
                          pytb-state-pending until the server is back
   - TTS chapter audio -> cache-first in pytb-tts-v1 (bounded), so a chapter
                          that was listened to once can be heard offline; its
                          meta request stays network-first
   - other APIs        -> network; polite JSON 503 while offline
   - navigation        -> network first, cached shell while offline

   pytb-v2-offline holds whole books downloaded from the library page. It is
   never evicted by activate() nor by the KEEP budget — books leave only
   through the library's offline manager. */

const CACHE = "pytb-app-v2";
const OFFLINE = "pytb-v2-offline";
const AUDIO = "pytb-tts-v1";
/** Offline packs: written by the downloader, read by the player, never evicted
    here (the user chose to spend the space, and the server keeps a copy). */
const OFFLINE_AUDIO = "pytb-tts-offline";
/** Position/bookmark writes the server has not seen yet (see stashStateWrite). */
const PENDING = "pytb-state-pending";
/* Two budgets in one cache. The precached shell is the oldest thing in it, so a
   single oldest-first budget evicted the app's own JS after ~160 covers and the
   next offline start was a blank page. */
const KEEP = 160;
const ASSET_KEEP = 400;
/* Every cached chapter bundle is an hour of speech: keep a handful, not all of
   them, so a long book cannot fill the phone's quota. */
const AUDIO_KEEP = 24;
/* /fonts/ belongs here: the reading faces are content-addressed by name and only
   change with a new build, and offline reading must not need the network. */
const ASSET_RX = /^\/(assets\/|fonts\/|icon-|favicon|cover-placeholder)/;
const CONTENT_RX = /\/api\/reader\/(meta|toc|doc|chapter|image|res)\?|\/api\/(books\/preview|books\/cover|reader\/chapter)\?|\/api\/library(\?|$)/;

/* The text itself. `doc` and `chapter` describe the same paragraphs, so they are
   refreshed together: a re-translated chapter must not open with the old words,
   nor pair new words with an old paragraph list. */
const TEXT_RX = /\/api\/reader\/(doc|chapter)\?/;

/* The shell is one HTML file plus content-hashed JS/CSS. The hashes are only
   known at build time, so the worker reads them out of index.html while
   installing: without this the very first offline reload shows an empty page,
   because assets fetched before the worker took control were never cached (the
   registration happens after `load`). */
/* The reader embeds chapters in an iframe, which links its own stylesheet of
   @font-face rules (/fonts/reader.css) — precaching that plus the default faces
   means a downloaded book still reads in the chosen typeface with no network.
   The other ~55 faces are cached the first time a reader picks one (ASSET_RX
   stores what it fetches), which keeps install small and still offline-safe. */
const FONT_FILES = [
  "/fonts/reader.css",
  "/fonts/literata-latin-400.woff2",
  "/fonts/literata-vietnamese-400.woff2",
  "/fonts/literata-latin-400i.woff2",
  "/fonts/literata-vietnamese-400i.woff2",
  "/fonts/literata-latin-700.woff2",
  "/fonts/literata-vietnamese-700.woff2",
  "/fonts/be-vietnam-pro-latin-400.woff2",
  "/fonts/be-vietnam-pro-vietnamese-400.woff2",
  "/fonts/be-vietnam-pro-latin-600.woff2",
  "/fonts/be-vietnam-pro-vietnamese-600.woff2",
];

async function precacheShell(cache) {
  const response = await fetch("/", { cache: "no-store" });
  const html = await response.clone().text();
  await cache.put("/", response);
  const urls = new Set(["/manifest.webmanifest", ...FONT_FILES]);
  for (const match of html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)) urls.add(match[1]);
  await Promise.allSettled([...urls].map((url) => cache.add(url)));
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then(precacheShell)
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((key) => key !== CACHE && key !== OFFLINE && key !== AUDIO
            && key !== OFFLINE_AUDIO && key !== PENDING)
          .map((key) => caches.delete(key)),
      ))
      .then(() => self.clients.claim())
  );
});

function put(cache, request, response) {
  if (!response || response.status !== 200 || response.type === "opaque") return response;
  const copy = response.clone();
  cache.put(request, copy)
    .then(() => cache.keys())
    .then((keys) => {
      const content = keys.filter((key) => CONTENT_RX.test(key.url));
      const assets = keys.filter((key) => ASSET_RX.test(new URL(key.url).pathname));
      return Promise.all([
        ...content.slice(0, Math.max(0, content.length - KEEP)),
        ...assets.slice(0, Math.max(0, assets.length - ASSET_KEEP)),
      ].map((key) => cache.delete(key)));
    })
    .catch(() => { /* quota: response is still valid */ });
  return response;
}

async function matchOffline(request) {
  try {
    return await (await caches.open(OFFLINE)).match(request);
  } catch {
    return undefined;
  }
}

function offlineJson() {
  return new Response(
    JSON.stringify({ error: "Mất kết nối máy chủ (đang ngoại tuyến)." }),
    { status: 503, headers: { "Content-Type": "application/json; charset=utf-8" } },
  );
}

function offlineHtml() {
  return new Response(
    "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>Offline</title></head>" +
    "<body style=\"font:15px/1.6 system-ui,sans-serif;margin:3rem auto;max-width:28rem;text-align:center\">" +
    "<p>Đang ngoại tuyến — nội dung này chưa được tải về.</p>" +
    "<p style=\"color:#888\">Offline — this content has not been downloaded.</p></body></html>",
    { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } },
  );
}

/* A downloaded book answers before the visited copy when offline, so newer text
   seen online has to reach it too, or going offline would bring the old words
   back. Only entries the download already holds are touched. */
function refreshDownloaded(request, copy) {
  caches.open(OFFLINE)
    .then(async (cache) => {
      if (await cache.match(request)) await cache.put(request, copy);
    })
    .catch(() => { /* quota: the older download still reads */ });
}

/* Network first, downloaded book as the fallback. Chapter documents, reading
   position and annotations must never be served stale while the server is
   reachable, yet have to survive an offline reading session. */
async function fresh(request, shell) {
  try {
    const response = await fetch(request);
    if (response.ok) {
      const copy = response.clone();
      const job = caches.open(shell ? CACHE : OFFLINE).then((cache) =>
        shell ? put(cache, request, copy) : cache.put(request, copy));
      job.catch(() => { /* quota: the response is still valid */ });
      if (shell) refreshDownloaded(request, response.clone());
    }
    return response;
  } catch {
    const offline = await matchOffline(request);
    if (offline) return offline;
    if (shell) {
      const hit = await (await caches.open(CACHE)).match(request);
      if (hit) return hit;
    }
    return request.mode === "navigate" ? offlineHtml() : offlineJson();
  }
}

function stateKey(path) {
  return `/api/reader/state?${new URLSearchParams({ path })}`;
}

function jsonResponse(value) {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
}

async function readJson(cache, key) {
  const hit = await cache.match(key);
  if (!hit) return null;
  const value = await hit.json().catch(() => null);
  return value && typeof value === "object" ? value : null;
}

/* The server's own rule (webui/reader_state.update_state): a write carries only
   the keys it owns, bookmarks union by id, removal is explicit. */
function mergeState(current, patch) {
  const next = { ...current };
  for (const [key, value] of Object.entries(patch || {})) {
    if (key === "rev" || key === "bookmarks" || key === "unbookmark") continue;
    next[key] = value;
  }
  if (Array.isArray(patch?.bookmarks)) {
    const known = Array.isArray(next.bookmarks) ? next.bookmarks : [];
    const seen = new Set(known.map((mark) => mark.id));
    next.bookmarks = [...patch.bookmarks.filter((mark) => !seen.has(mark.id)), ...known];
  }
  if (Array.isArray(patch?.unbookmark)) {
    const gone = new Set(patch.unbookmark);
    next.bookmarks = (next.bookmarks || []).filter((mark) => !gone.has(mark.id));
  }
  return next;
}

/* Two offline writes in a row become one: later positions win, bookmark edits
   accumulate. */
function mergePending(pending, patch) {
  const next = mergeState(pending || {}, patch);
  const gone = new Set([...(pending?.unbookmark || []), ...(patch?.unbookmark || [])]);
  for (const mark of patch?.bookmarks || []) gone.delete(mark.id);
  delete next.unbookmark;
  if (gone.size) next.unbookmark = [...gone];
  return next;
}

/* The page's own newer save reached the server: whatever it covers must not be
   replayed over it later. */
async function dropPending(path, saved) {
  const cache = await caches.open(PENDING);
  const pending = await readJson(cache, stateKey(path));
  if (!pending) return;
  for (const key of Object.keys(saved || {})) {
    if (key !== "bookmarks" && key !== "unbookmark") delete pending[key];
  }
  if (Object.keys(pending).length) await cache.put(stateKey(path), jsonResponse(pending));
  else await cache.delete(stateKey(path));
}

/* Send what was saved offline before answering the first online read. Another
   device may have read further meanwhile; following is forward only, so an older
   position is dropped while the bookmarks still go through. */
async function replayPending(request) {
  const path = new URL(request.url).searchParams.get("path") || "";
  const cache = await caches.open(PENDING);
  const pending = await readJson(cache, stateKey(path));
  if (!pending) return;
  const current = await fetch(request.clone());
  if (!current.ok) return;
  const remote = await current.json();
  const state = { ...pending };
  if ((Number(remote?.pos?.ch) || 0) > (Number(state.pos?.ch) || 0)) {
    delete state.pos;
    delete state.settings;
  }
  if (Object.keys(state).length) {
    const sent = await fetch("/api/reader/state", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path, state }),
    });
    if (!sent.ok) return;
  }
  await cache.delete(stateKey(path));
}

async function readState(request) {
  try {
    await replayPending(request);
  } catch { /* still offline: the queued write waits for the next read */ }
  return fresh(request, false);
}

/* A position saved while offline is merged into the book cache under the GET URL
   so the next read resumes where the reader left off, and queued for the server. */
async function stashStateWrite(request) {
  let stash = null;
  try {
    stash = request.clone();
  } catch { /* body unusable: fall through to plain network */ }
  try {
    const response = await fetch(request);
    if (response.ok && stash) {
      const payload = await stash.json().catch(() => null);
      await dropPending(String(payload?.path ?? ""), payload?.state)
        .catch(() => { /* storage: the save itself went through */ });
    }
    return response;
  } catch {
    try {
      const payload = await stash.json();
      const key = stateKey(String(payload?.path ?? ""));
      const cache = await caches.open(OFFLINE);
      await cache.put(key, jsonResponse(mergeState(await readJson(cache, key), payload?.state)));
      const queue = await caches.open(PENDING);
      await queue.put(key, jsonResponse(mergePending(await readJson(queue, key), payload?.state)));
      return jsonResponse({ ok: true, offline: true });
    } catch {
      return offlineJson();
    }
  }
}

/* Chapter audio is one long MP3 per paragraph run: cache the whole file and answer
   later range requests with it. A browser that asked for `Range: bytes=…` still
   plays a 200 with the full body — it just cannot seek inside it, which is the
   right trade for listening offline. */
async function audioResponse(request) {
  const cache = await caches.open(AUDIO);
  const hit = await cache.match(request.url);
  if (hit) return hit;
  let response;
  try {
    response = await fetch(request);
  } catch {
    return offlineJson();
  }
  if (response.status === 206) return response; // partial: nothing worth keeping
  if (response.status !== 200) return response;
  const copy = response.clone();
  cache.put(request.url, copy)
    .then(() => cache.keys())
    .then((keys) => {
      if (keys.length > AUDIO_KEEP) cache.delete(keys[0]);
    })
    .catch(() => { /* quota: the response is still valid */ });
  return response;
}

/* The meta request decides which paragraphs are in the file; while online it must
   be current, offline the cached copy is better than nothing. The audio keeps its
   URL when a chapter is rendered again, so a changed timeline is the only sign
   that the cached bytes are old: drop them before the page asks for the file. */
async function audioMeta(request) {
  try {
    const response = await fetch(request);
    if (response.ok) {
      const copy = response.clone();
      const text = await response.clone().text();
      try {
        const cache = await caches.open(AUDIO);
        const known = await cache.match(request.url);
        if (!known || (await known.text()) !== text) {
          await cache.delete(request.url.replace(/([?&])meta=1(&|$)/, (_all, open, close) => (close ? open : "")));
        }
        await cache.put(request.url, copy);
      } catch { /* quota */ }
    }
    return response;
  } catch {
    const hit = await (await caches.open(AUDIO)).match(request.url);
    return hit || offlineJson();
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname === "/api/reader/state" || url.pathname === "/api/reader/annotations") {
    if (request.method === "GET") {
      event.respondWith(url.pathname === "/api/reader/state" ? readState(request) : fresh(request, false));
      return;
    }
    if (request.method === "PUT" && url.pathname === "/api/reader/state") {
      event.respondWith(stashStateWrite(request));
      return;
    }
    return; // annotation writes go straight to the network
  }

  if (request.method !== "GET") return;

  if (url.pathname === "/api/tts/chapter-audio") {
    event.respondWith(url.searchParams.get("meta") === "1" ? audioMeta(request) : audioResponse(request));
    return;
  }
  // Downloaded offline packs answer from `pytb-tts-offline` with no network at
  // all (the downloader wrote both the bytes and the timeline). A chapter that
  // was never downloaded falls through to the server, which builds it on demand.
  if (url.pathname === "/api/tts/offline/chapter") {
    event.respondWith(
      caches.open(OFFLINE_AUDIO).then((cache) =>
        cache.match(request).then((hit) => hit || fetch(request))
      )
    );
    return;
  }
  if (url.pathname.startsWith("/api/tts") || url.pathname.startsWith("/api/music")) return;

  if (ASSET_RX.test(url.pathname)) {
    event.respondWith(
      caches.open(CACHE).then((cache) =>
        cache.match(request).then((hit) => hit || fetch(request).then((response) => put(cache, request, response)))
      )
    );
    return;
  }

  // `cache: "reload"` is the downloader refreshing a book. It must fail when the
  // server is away: answered with the old copy, it would report an update that
  // never happened.
  if (CONTENT_RX.test(request.url) && request.cache === "reload" && request.mode !== "navigate") return;

  // `refresh=1` is the library's own button: it asked for the server's answer.
  if (TEXT_RX.test(request.url)
    || (CONTENT_RX.test(request.url) && url.searchParams.get("refresh") === "1")) {
    event.respondWith(fresh(request, true));
    return;
  }

  if (CONTENT_RX.test(request.url)) {
    event.respondWith(
      caches.open(CACHE).then((cache) =>
        cache.match(request).then((hit) => {
          const network = fetch(request)
            .then((response) => put(cache, request, response))
            .catch(async () => (await matchOffline(request)) || hit || offlineJson());
          return hit || network;
        })
      )
    );
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          // Every route renders the same shell: keep the newest copy for offline.
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE).then((cache) => cache.put("/", copy)).catch(() => { /* quota */ });
          }
          return response;
        })
        .catch(async () => (await caches.match("/")) || offlineHtml())
    );
    return;
  }

  // Search, lookup, TTS… need the server: answer politely so the UI can show
  // its own "needs a connection" message instead of a dead fetch.
  event.respondWith(
    fetch(request).catch(async () => (await caches.match(request)) || offlineJson())
  );
});
