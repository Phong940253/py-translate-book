/**
 * Which source plays a chapter, and where inside it to start.
 *
 * The reader has three ways to hear a chapter: a downloaded **pack** (one small
 * Opus file per chapter, already on the device), the server **bundle** (a slice
 * of the whole chapter, starting at the requested paragraph) and the sentence
 * **stream** (one blob per sentence). This module owns the first decision —
 * which of the two continuous sources to use — because both the offline pack and
 * the bundle answer with the same `ChapterAudioMeta` shape, and the difference
 * that matters to the caller is *coverage*: a pack holds the entire chapter,
 * while a bundle only answers for the paragraph it was asked from.
 */
import type { ChapterAudioMeta } from "../../../lib/api";
import { getTtsCacheStatus, getTtsStatus, startTtsCache } from "../../../lib/api";
import { offlineAudioChapter } from "../../../lib/offlineAudio";

export type ChapterSource = {
  meta: ChapterAudioMeta;
  /** The pack's URL when the source is a downloaded pack. */
  url?: string;
  /** Can playback start at the requested paragraph with this source? */
  covered: boolean;
};

/** The pack's timeline, served from the Cache API — no network involved. */
async function readPackMeta(url: string): Promise<ChapterAudioMeta | null> {
  try {
    const response = await fetch(url);
    if (!response.ok) return null;
    const data = (await response.json()) as ChapterAudioMeta;
    return data?.available && data.items?.length ? data : null;
  } catch {
    return null;
  }
}

export async function resolveChapterSource(options: {
  path: string;
  chapter: number;
  voice: string;
  /** Document item the reader asked to start from. */
  index: number;
  loadBundle: (
    chapter: number,
    voice: string,
    from: number,
  ) => Promise<ChapterAudioMeta | null>;
}): Promise<ChapterSource | null> {
  const { path, chapter, voice, index, loadBundle } = options;
  if (path) {
    const pack = offlineAudioChapter(path, chapter, voice);
    if (pack) {
      const meta = await readPackMeta(pack.metaUrl);
      if (meta) return { meta, url: pack.url, covered: true };
    }
  }
  const meta = await loadBundle(chapter, voice, index);
  if (!meta) return null;
  return { meta, covered: meta.items.length > 0 && meta.items[0].i === index };
}

/**
 * The paragraph to start at for a click on document item `first`.
 *
 * A selection in a trailing block — a quote or a footnote after the last
 * paragraph — matches no paragraph, and `index ?? 0` then started the whole
 * chapter from the top. Walk back to the nearest paragraph instead; `null` means
 * there is nothing to read.
 */
export function paragraphIndexFor(
  items: Array<{ type?: string; text?: string }>,
  first: number,
): number | null {
  if (!items.length) return null;
  for (let back = Math.min(first, items.length - 1); back >= 0; back -= 1) {
    const item = items[back];
    if (item?.type === "p" && item.text?.trim()) return back;
  }
  return null;
}

/** How long the reader is willing to wait for the server to render a chapter
 *  before it gives up and streams sentences instead. A cold engine loads the
 *  model first (~20 s) and then renders the chapter piece by piece (~25 s per
 *  18 minutes of audio), so this is generous on purpose. */
const RENDER_TIMEOUT_MS = 180000;
/** How long to keep asking while the model itself is still loading. */
const MODEL_WAIT_MS = 90000;
const RENDER_POLL_MS = 2000;

/**
 * Ask the server to render this chapter and wait for the bundle.
 *
 * The reader used to fall back to the sentence stream whenever a chapter had no
 * cached audio — which is *every* chapter the first time it is read. That path
 * is one blob per sentence: it stops with the screen off, it needs a fetch
 * between sentences, and it is the thing the bundle replaced. Waiting a few
 * seconds for the whole chapter is strictly better than playing it sentence by
 * sentence, so the stream is now the last resort instead of the default.
 */
export async function requestBundle(options: {
  path: string;
  chapter: number;
  voice: string;
  index: number;
  loadBundle: (chapter: number, voice: string, from: number) => Promise<ChapterAudioMeta | null>;
  /** Called with 0-100 while rendering, or `null` for "no percentage yet". */
  onProgress?: (percent: number | null) => void;
  /** The session was cancelled (token changed, reader pressed stop). */
  cancelled?: () => boolean;
  /** Drop the cached "no bundle" answer before polling again. */
  reload?: () => void;
}): Promise<ChapterSource | null> {
  const { path, chapter, voice, index, loadBundle, onProgress, cancelled, reload } = options;
  reload?.();
  const stop = () => Boolean(cancelled && cancelled());
  // The render job is refused while the TTS model is still loading
  // ("tts not ready (state=loading)") — which is exactly the state a server is
  // in when the reader opens a chapter it has never read. Asking again, with a
  // status call in between (that is what starts the warm-up), turns the refusal
  // into a short wait instead of a fall back to sentence-by-sentence audio.
  let started = false;
  const warmDeadline = Date.now() + MODEL_WAIT_MS;
  while (!started && Date.now() < warmDeadline) {
    if (stop()) return null;
    try {
      // `chapters: 1` = just this one; the job skips chapters that are complete
      // already, so a second press is cheap.
      await startTtsCache(path, chapter, 1, voice || undefined);
      started = true;
    } catch {
      onProgress?.(null);
      await new Promise((resolve) => setTimeout(resolve, RENDER_POLL_MS));
      await getTtsStatus().catch(() => null);
    }
  }
  if (!started) return null;
  const deadline = Date.now() + RENDER_TIMEOUT_MS;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, RENDER_POLL_MS));
    if (stop()) return null;
    // Every poll has to go to the network: `loadBundle` remembers a "no bundle"
    // answer, so without this the first 409 is cached and the loop waits out its
    // whole timeout while the server is happily rendering.
    reload?.();
    const meta = await loadBundle(chapter, voice, index);
    if (meta) return { meta, covered: meta.items.length > 0 && meta.items[0].i === index };
    const status = await getTtsCacheStatus().catch(() => null);
    const job = status?.job;
    const done = job?.pieces_done ?? 0;
    const total = job?.pieces_total ?? 0;
    if (total > 0) {
      const percent = Math.min(99, Math.round((done / total) * 100));
      onProgress?.(percent);
    } else {
      onProgress?.(null);
    }
    if (job?.error) return null;
  }
  return null;
}

/**
 * The source to play, rendering the chapter first when it has no audio yet.
 *
 * One call for the caller: a pack or a cached bundle answers immediately, and
 * otherwise the server is asked to render the chapter while the reader shows a
 * progress line. Returning `null` means "nothing continuous is available" and
 * the caller may stream sentences — the last resort, not the default.
 */
export async function ensureChapterSource(options: {
  path: string;
  chapter: number;
  voice: string;
  index: number;
  loadBundle: (chapter: number, voice: string, from: number) => Promise<ChapterAudioMeta | null>;
  /** Progress text for the UI; `""` clears it. */
  onNotice?: (text: string) => void;
  cancelled?: () => boolean;
  /** Forget a cached "no audio yet" answer before asking the server to render. */
  reload?: () => void;
}): Promise<ChapterSource | null> {
  const direct = await resolveChapterSource(options);
  if (direct || (options.cancelled && options.cancelled())) return direct;
  options.onNotice?.("Đang tạo audio cho chương này…");
  const waited = await requestBundle({
    ...options,
    onProgress: (percent) => options.onNotice?.(percent == null
      ? "Đang tạo audio cho chương này…"
      : `Đang tạo audio cho chương này… ${percent}%`),
  });
  options.onNotice?.("");
  return waited;
}
