/** The two read-aloud settings kept between sessions.

    Their own module because `localStorage` can throw (private mode, quota) and
    every caller would otherwise repeat the same three-line guard. */

export const VOICE_KEY = "v2.tts.voice";
export const RATE_KEY = "v2.tts.rate";

export function storedVoice(): string {
  try {
    return localStorage.getItem(VOICE_KEY) || "";
  } catch {
    return "";
  }
}

export function storedRate(): number {
  try {
    const value = Number(localStorage.getItem(RATE_KEY));
    if (Number.isFinite(value) && value >= 0.6 && value <= 2) return value;
  } catch {
    // ignore
  }
  return 1;
}
