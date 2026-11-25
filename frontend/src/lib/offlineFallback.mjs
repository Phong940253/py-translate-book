/* A read that the network could not answer, served from the copy a "tải về
   offline" run left in the Cache API.
   In the Android build the API lives on another host, so the page's own
   requests never pass through the service worker: when the phone is offline the
   browser cannot fall back for us the way it does on the web. The downloader
   stores exactly the URLs `apiUrl()` produces, so a plain cache lookup on the
   same string is the offline copy.
   Never throws — an offline request without a cached answer must still fail the
   way it failed before. */

export async function cachedResponse(url) {
  try {
    if (typeof caches === "undefined") return null;
    return (await caches.match(url)) ?? null;
  } catch {
    return null;
  }
}

/** JSON from the downloaded copy, or null when there is none. */
export async function cachedJson(url) {
  const response = await cachedResponse(url);
  if (!response) return null;
  try {
    return await response.json();
  } catch {
    return null;
  }
}
