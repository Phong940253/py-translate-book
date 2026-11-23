/**
 * Rules for a voice-cloning clip, kept out of the page so they can be tested.
 *
 * The server enforces the same limits (pytb/tts/voicestore.py); this side only
 * exists to refuse an obviously wrong file before a 25 MB upload crosses the
 * wire, and to explain *why* in the user's language.
 */

/** Mirrors voicestore.MAX_BYTES (25 MB). */
export const MAX_CLIP_BYTES = 25 * 1024 * 1024;
/** Mirrors voicestore.MIN_SECONDS — below this there is no voice to copy. */
export const MIN_CLIP_SECONDS = 2;
/** Mirrors voicestore.MAX_SECONDS — the model reads at most 8 s anyway. */
export const MAX_CLIP_SECONDS = 30;
export const MAX_NAME_CHARS = 40;

const AUDIO_EXTENSIONS = [".wav", ".mp3", ".flac", ".ogg", ".oga", ".m4a", ".aac", ".opus", ".webm"];

/** The sample line played by "Nghe thử"; short on purpose (one render). */
export const PREVIEW_TEXT =
  "Xin chào, đây là giọng đọc của bạn trong ứng dụng dịch sách.";

function extension(name) {
  const text = String(name || "").toLowerCase();
  const dot = text.lastIndexOf(".");
  return dot < 0 ? "" : text.slice(dot);
}

/**
 * Why this file cannot be used as a reference clip, or null when it can.
 *
 * Extension *and* mime are checked loosely: a browser reports
 * `application/octet-stream` for a .wav dragged from a folder on Windows, and
 * refusing that would be a lie. The server decodes with soundfile, which is the
 * only real test.
 */
export function clipError(file) {
  if (!file) return "Chưa chọn file audio.";
  if (!extension(file.name) || !AUDIO_EXTENSIONS.includes(extension(file.name))) {
    return `Chỉ nhận file audio (${AUDIO_EXTENSIONS.join(", ")}).`;
  }
  if (Number(file.size) > MAX_CLIP_BYTES) {
    return `File lớn hơn ${Math.round(MAX_CLIP_BYTES / (1024 * 1024))} MB.`;
  }
  if (Number(file.size) < 1024) return "File quá nhỏ để là một đoạn thu.";
  return null;
}

/** Why this name cannot be used, or null when it can. */
export function nameError(name) {
  const text = String(name || "").trim();
  if (!text) return "Đặt tên cho giọng đọc (ví dụ: “Giọng Minh Anh”).";
  if ([...text].length > MAX_NAME_CHARS) return `Tên giọng dài quá ${MAX_NAME_CHARS} ký tự.`;
  return null;
}

/** "6,4 s" — a clip length a person can read at a glance. */
export function formatSeconds(seconds) {
  const value = Number(seconds) || 0;
  return `${value.toFixed(1).replace(".", ",")} s`;
}

/** "12/11/2025" from a unix timestamp (seconds). */
export function formatCreated(created) {
  const ms = Number(created) * 1000;
  if (!ms) return "";
  const date = new Date(ms);
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(date.getDate())}/${pad(date.getMonth() + 1)}/${date.getFullYear()}`;
}

/** Sort order of the list: own voices first, then A→Z. */
export function sortVoices(voices) {
  return [...(voices || [])].sort((a, b) =>
    String(a.label || "").localeCompare(String(b.label || ""), "vi"),
  );
}
