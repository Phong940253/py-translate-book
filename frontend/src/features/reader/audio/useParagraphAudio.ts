/**
 * The sentence-by-sentence player's buffer.
 *
 * `/api/tts/stream` only emits once the backend has synthesized a sentence, so
 * without a frontend buffer playback stalled at every paragraph start ("read,
 * then load"). Paragraphs around the playing one are fetched a few ahead and
 * kept as WAV chunks: replaying a paragraph from the buffer is gapless, and a
 * paragraph streamed for the first time still starts as soon as its first
 * sentence exists.
 *
 * The buffer is per chapter: `resetBuffer()` on a chapter change bumps the epoch
 * so an in-flight fetch from the previous chapter cannot write its chunks into
 * the fresh buffer (the indices collide).
 */
import { useCallback, useRef } from "react";
import { synthesizeTtsStream } from "../../../lib/api";
import type { ReaderItem } from "../readerDom";
import type { TtsChunk } from "./ttsTypes";

/** Paragraphs buffered around the playing one so playback never waits on the
 *  network mid-chapter (the whole point of preloading the stream). */
const PREFETCH_AHEAD = 3;

type Buffered = { voice: string; chunks: TtsChunk[] };

export function useParagraphAudio({
  itemsRef,
  voiceRef,
}: {
  itemsRef: React.RefObject<ReaderItem[]>;
  voiceRef: React.RefObject<string>;
}) {
  const chunkCacheRef = useRef(new Map<number, Buffered>());
  const inflightRef = useRef(new Map<number, Promise<TtsChunk[]>>());
  const fetchAbortRef = useRef<AbortController | null>(null);
  // Bumped on chapter change so an in-flight fetch from the previous chapter
  // never writes its chunks into the fresh buffer (indices collide).
  const cacheEpochRef = useRef(0);

  /** Throw away the whole buffer (chapter change). */
  const resetBuffer = useCallback(() => {
    cacheEpochRef.current += 1;
    fetchAbortRef.current?.abort();
    fetchAbortRef.current = null;
    chunkCacheRef.current.clear();
    inflightRef.current.clear();
  }, []);

  /** Stop the fetches in flight but keep what is already buffered (stop/pause). */
  const abortInflight = useCallback(() => {
    fetchAbortRef.current?.abort();
    fetchAbortRef.current = null;
    inflightRef.current.clear();
  }, []);

  const paragraphAt = useCallback((from: number) => {
    const itemsNow = itemsRef.current;
    for (let index = Math.max(0, from); index < itemsNow.length; index += 1) {
      if (itemsNow[index].type === "p" && itemsNow[index].text?.trim()) return index;
    }
    return null;
  }, []);

  // Buffered audio per paragraph index: [voiceKey, chunks]. /api/tts/stream
  // only emits once the backend synthesizes a sentence, so without a frontend
  // buffer playback stalled at paragraph starts ("read then load"). The cache
  // is primed a few paragraphs ahead and never re-requests a warm entry.

  /** Fetch one paragraph into the buffer (deduped; aborted by stop()). */
  const fetchParagraph = useCallback((index: number): Promise<TtsChunk[]> => {
    const text = itemsRef.current[index]?.text?.trim();
    if (!text) return Promise.resolve([]);
    const voiceNow = voiceRef.current;
    const cached = chunkCacheRef.current.get(index);
    if (cached && cached.voice === voiceNow) return Promise.resolve(cached.chunks);
    const existing = inflightRef.current.get(index);
    if (existing) return existing;
    const controller = fetchAbortRef.current || new AbortController();
    fetchAbortRef.current = controller;
    const epoch = cacheEpochRef.current;
    const task = (async () => {
      const chunks: TtsChunk[] = [];
      const stream = synthesizeTtsStream(text, voiceNow || null, controller.signal);
      for await (const part of stream) {
        chunks.push({ header: { s: part.header.s, e: part.header.e }, wav: part.wav });
      }
      if (cacheEpochRef.current === epoch) {
        chunkCacheRef.current.set(index, { voice: voiceNow, chunks });
      }
      return chunks;
    })();
    inflightRef.current.set(index, task);
    task.catch(() => undefined).finally(() => {
      if (inflightRef.current.get(index) === task) inflightRef.current.delete(index);
    });
    return task;
  }, []);

  /** Warm the buffer for the next few paragraphs so playback never waits on the
   *  network, and drop audio that fell too far behind to bound memory. */
  const primeCache = useCallback((center: number) => {
    let cursor = paragraphAt(center);
    for (let count = 0; cursor != null && count <= PREFETCH_AHEAD; count += 1) {
      void fetchParagraph(cursor).catch(() => undefined);
      cursor = paragraphAt(cursor + 1);
    }
    for (const key of Array.from(chunkCacheRef.current.keys())) {
      if (key < center - 3) chunkCacheRef.current.delete(key);
    }
  }, [fetchParagraph, paragraphAt]);

  /** Audio of one paragraph: replayed from the buffer when warm, otherwise
   *  streamed sentence-by-sentence (fast first sound) while filling the buffer
   *  so the next pass is gapless. */
  const paragraphAudio = useCallback((index: number): AsyncGenerator<TtsChunk> => {
    const voiceNow = voiceRef.current;
    const text = itemsRef.current[index]?.text?.trim();
    const cached = chunkCacheRef.current.get(index);
    const inflight = inflightRef.current.get(index);
    const controller = fetchAbortRef.current || new AbortController();
    fetchAbortRef.current = controller;
    const epoch = cacheEpochRef.current;
    return (async function* () {
      if (!text) return;
      if (cached && cached.voice === voiceNow) {
        for (const chunk of cached.chunks) yield chunk;
        return;
      }
      if (inflight) {
        for (const chunk of await inflight) yield chunk;
        return;
      }
      const chunks: TtsChunk[] = [];
      const stream = synthesizeTtsStream(text, voiceNow || null, controller.signal);
      for await (const part of stream) {
        const chunk = { header: { s: part.header.s, e: part.header.e }, wav: part.wav };
        chunks.push(chunk);
        yield chunk;
      }
      if (cacheEpochRef.current === epoch) {
        chunkCacheRef.current.set(index, { voice: voiceNow, chunks });
      }
    })();
  }, []);

  return { paragraphAt, fetchParagraph, primeCache, paragraphAudio, resetBuffer, abortInflight };
}
