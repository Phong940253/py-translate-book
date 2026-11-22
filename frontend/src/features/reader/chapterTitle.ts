/** A chapter's title from the book index, or a numbered fallback. */
import type { ReaderMeta } from "../../lib/api";

export function chapterTitle(meta: ReaderMeta | undefined, n: number) {
  return meta?.chapters.find((chapter) => chapter.n === n)?.title || `Chương ${n}`;
}
