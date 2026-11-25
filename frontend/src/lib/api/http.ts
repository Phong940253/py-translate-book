/**
 * API client — http.
 *
 * The one place that talks to `fetch`: JSON body, error message unwrapped from
 * the server's `{error}` payload, `FormData` sent untouched (music upload).
 */

import { apiUrl } from "../apiBase.mjs";

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const response = await fetch(apiUrl(path), {
    headers: isFormData ? init?.headers : { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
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
