/**
 * API client — tts.
 *
 * Part of the frontend API client; `lib/api` re-exports every module so callers
 * keep importing from `../lib/api`.
 */

import { apiUrl } from "../apiBase.mjs";
import { cachedJson } from "../offlineFallback.mjs";
import { request } from "./http";

export type TtsVoice = { id: string; label?: string; gender?: string; region?: string; custom?: boolean };

export type TtsStatus = {
  state: string;
  ready?: boolean;
  load_seconds?: number;
  error?: string | null;
  voices: TtsVoice[];
  default: string | null;
};

export type TtsCacheJob = {
  state: "running" | "done" | "stopped" | "error";
  book?: string;
  ch?: number;
  ch_from?: number;
  chapters?: number;
  ch_now?: number;
  ch_done?: number;
  pieces_done?: number;
  pieces_total?: number;
  chars_done?: number;
  chars_total?: number;
  eta?: number | null;
  elapsed?: number;
  error?: string | null;
  /** chapter the job is waiting for the translator to reach */
  waiting_chapter?: number | null;
  /** chapters skipped because they still had no translation */
  skipped_chapters?: number[];
  /** engine instances used in parallel right now */
  workers?: number;
  /** true when the count is chosen per chapter instead of fixed */
  auto_workers?: boolean;
  /** upper bound the job may scale to */
  max_workers?: number;
  /** per engine: the chapter and paragraph it is rendering right now */
  active?: TtsCacheActive[];
};

export type TtsCacheActive = {
  slot: number;
  ch: number;
  piece: number;
  pieces: number;
  chars?: number;
};

export type TtsCacheStatus = {
  disk?: { bytes?: number; files?: number };
  job?: TtsCacheJob | null;
};

export type TtsChapterCacheStatus = {
  n: number;
  cached: number;
  bytes: number;
};

export function getTtsStatus() {
  return request<TtsStatus>("/api/tts/voices");
}

/** A voice cloned from a clip the user recorded (see pytb/tts/voicestore.py). */
export type CustomVoice = {
  id: string;
  label: string;
  seconds: number;
  sample_rate: number;
  bytes: number;
  created: number;
};

export function getCustomVoices() {
  return request<{ voices: CustomVoice[] }>("/api/tts/voices/custom");
}

/** Upload the reference clip; the server clones and enrols it in one call. */
export function addCustomVoice(file: File, name: string) {
  const body = new FormData();
  body.append("file", file);
  body.append("name", name);
  return request<{ voice: CustomVoice }>("/api/tts/voices/custom", { method: "POST", headers: {}, body });
}

export function deleteCustomVoice(id: string) {
  return request<{ removed: CustomVoice }>(`/api/tts/voices/custom/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

/** One cached chapter as a single seekable MP3 (see webui/tts_audio.py). */

export type ChapterAudioMeta = {
  available: boolean;
  reason?: "not-cached" | "partial";
  missing?: number[];
  /** `start`/`dur` come from the MP3 frame count, not from a sample estimate. */
  exact?: boolean;
  total: number;
  sr: number;
  bytes: number;
  items: {
    i: number;
    start: number;
    dur: number;
    /** Cumulative byte offset of this paragraph in the virtual file. */
    bstart?: number;
    /** Byte length of this paragraph's audio. */
    blen?: number;
    parts: number[][];
  }[];
};

export function chapterAudioUrl(
  path: string,
  n: number,
  voice?: string | null,
  from = 0,
) {
  const query = new URLSearchParams({ path, n: String(n) });
  if (voice) query.set("voice", voice);
  // `from` is a document item index: the file then *begins* at that paragraph,
  // so "read from here" needs no client-side seek (see webui/tts_audio.py).
  if (from > 0) query.set("from", String(from));
  return apiUrl(`/api/tts/chapter-audio?${query.toString()}`);
}

/** Paragraph timing of the same URL; throws-free (a cold chapter answers 409). */

export async function getChapterAudioMeta(
  path: string,
  n: number,
  voice?: string | null,
  from = 0,
): Promise<ChapterAudioMeta | null> {
  const url = `${chapterAudioUrl(path, n, voice, from)}&meta=1`;
  let response: Response;
  try {
    response = await fetch(url);
  } catch {
    // Offline in the Android build: the audio cache still has the manifest.
    const cached = await cachedJson<ChapterAudioMeta>(url);
    return cached?.available && cached.items?.length ? cached : null;
  }
  if (!response.ok) return null;
  const data = (await response.json()) as ChapterAudioMeta;
  return data?.available && data.items?.length ? data : null;
}

export function getTtsCacheStatus() {
  return request<TtsCacheStatus>("/api/tts/cache/status");
}

export function inspectTtsCache(path: string, ch: number, voice?: string | null) {
  const query = new URLSearchParams({ path, ch: String(ch) });
  if (voice) query.set("voice", voice);
  return request<TtsCacheStatus & { ch: number; voice: string; pieces: number; cached: number }>(
    `/api/tts/cache/inspect?${query.toString()}`,
  );
}

export function inspectTtsCacheChapters(path: string, voice?: string | null) {
  const query = new URLSearchParams({ path });
  if (voice) query.set("voice", voice);
  return request<TtsCacheStatus & { voice: string; chapters: TtsChapterCacheStatus[] }>(
    `/api/tts/cache/chapters?${query.toString()}`,
  );
}

export function startTtsCache(
  path: string,
  ch: number,
  chapters: number,
  voice?: string | null,
  /** 0 = scale per chapter, 1-4 = exactly that many engine instances */
  workers?: number,
) {
  return request<{ job: TtsCacheJob }>(
    "/api/tts/cache/start",
    {
      method: "POST",
      body: JSON.stringify({ path, ch, chapters, voice, workers }),
    },
  );
}

export function deleteTtsCacheChapter(path: string, ch: number, voice?: string | null) {
  return request<TtsCacheStatus & { ch: number; deleted: boolean; bytes: number }>(
    "/api/tts/cache/delete",
    { method: "POST", body: JSON.stringify({ path, ch, voice }) },
  );
}

export function deleteTtsCacheRange(
  path: string,
  from: number,
  to: number,
  voice?: string | null,
) {
  return request<
    TtsCacheStatus & { voice: string; from: number; to: number; chapters: number; bytes: number }
  >("/api/tts/cache/delete-range", {
    method: "POST",
    body: JSON.stringify({ path, from, to, voice }),
  });
}

export function stopTtsCache() {
  return request<TtsCacheStatus>("/api/tts/cache/stop", { method: "POST" });
}

export function clearTtsCache() {
  return request<TtsCacheStatus>("/api/tts/cache/clear", { method: "POST" });
}

export async function synthesizeTts(text: string, voice?: string | null): Promise<{ blob: Blob; segs: number[][] }> {
  const response = await fetch(apiUrl("/api/tts"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, voice }),
  });
  if (!response.ok) {
    const raw = await response.text();
    let message = `HTTP ${response.status}`;
    try {
      const data = JSON.parse(raw);
      if (data?.error) message = String(data.error);
    } catch {
      // keep HTTP message
    }
    throw new Error(message);
  }
  let segs: number[][] = [];
  try {
    segs = JSON.parse(response.headers.get("X-TTS-Segs") || "[]");
  } catch {
    segs = [];
  }
  return { blob: await response.blob(), segs };
}

export async function* synthesizeTtsStream(
  text: string,
  voice?: string | null,
  signal?: AbortSignal,
): AsyncGenerator<{ header: any; wav: Blob }> {
  const response = await fetch(apiUrl("/api/tts/stream"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, voice }),
    signal,
  });
  if (!response.ok) {
    const raw = await response.text();
    let message = `HTTP ${response.status}`;
    try {
      const data = JSON.parse(raw);
      if (data?.error) message = String(data.error);
    } catch {
      // keep HTTP message
    }
    throw new Error(message);
  }

  const reader = response.body?.getReader();
  if (!reader) throw new Error("No response body");

  const decoder = new TextDecoder();
  let buffer = new Uint8Array(0);

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    const newBuffer = new Uint8Array(buffer.length + value.length);
    newBuffer.set(buffer);
    newBuffer.set(value, buffer.length);
    buffer = newBuffer;

    while (buffer.length >= 4) {
      const view = new DataView(buffer.buffer, buffer.byteOffset, buffer.byteLength);
      const headerLen = view.getUint32(0, false);

      if (buffer.length < 4 + headerLen) break;

      const headerJson = decoder.decode(buffer.subarray(4, 4 + headerLen));
      const header = JSON.parse(headerJson);
      // The response is already 200 by the time a sentence fails, so the server
      // reports it in the stream; played as audio it was just silence.
      if (header.error) throw new Error(String(header.error));

      const wavOffset = 4 + headerLen;
      if (buffer.length < wavOffset + 4) break;

      const wavLenView = new DataView(buffer.buffer, buffer.byteOffset + wavOffset, buffer.byteLength - wavOffset);
      const wavLen = wavLenView.getUint32(0, false);

      if (buffer.length < wavOffset + 4 + wavLen) break;

      const wavBytes = buffer.subarray(wavOffset + 4, wavOffset + 4 + wavLen);
      yield { header, wav: new Blob([wavBytes], { type: "audio/wav" }) };

      buffer = buffer.subarray(wavOffset + 4 + wavLen);
    }
  }
}

export function formatDuration(seconds?: number | null) {
  if (!seconds || !Number.isFinite(seconds)) return "—";
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${m}:${String(s).padStart(2, "0")}`;
}

export function formatBytes(bytes?: number | null) {
  if (!bytes || !Number.isFinite(bytes)) return "";
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
