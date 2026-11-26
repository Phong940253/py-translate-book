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
