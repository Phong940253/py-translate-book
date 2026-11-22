/** Shared shapes of the read-aloud player. */

export type TtsState = "idle" | "loading" | "playing" | "paused";

/** One synthesized sentence as delivered by `/api/tts/stream`. */
export type TtsChunk = { header: { s: number; e: number }; wav: Blob };
