/**
 * API client — http.
 *
 * The one place that talks to `fetch`: JSON body, error message unwrapped from
 * the server's `{error}` payload, `FormData` sent untouched (music upload).
 */

import { apiUrl } from "../apiBase.mjs";
import { cachedJson } from "../offlineFallback.mjs";

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const url = apiUrl(path);
  let response: Response;
  try {
    response = await fetch(url, {
      headers: isFormData ? init?.headers : { "Content-Type": "application/json", ...(init?.headers || {}) },
      ...init,
    });
  } catch (error) {
    // Offline in the Android build: the API host is not this origin, so the
    // service worker cannot answer for it — use the downloaded copy.
    const writable = !init?.method || String(init.method).toUpperCase() === "GET";
    const cached = writable ? await cachedJson<T>(url) : null;
    if (cached !== null) return cached;
    throw error;
  }
  const text = await response.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!response.ok) {
    const message =
      body && typeof body === "object" && "error" in body
        ? String((body as { error: unknown }).error)
        : `HTTP ${response.status}`;
    throw new Error(message);
  }
  return body as T;
}
