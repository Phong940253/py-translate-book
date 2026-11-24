/** Types for `ttsTimeline.mjs` — the module is plain JS so `node --test` can
 *  import it (see `frontend/tests/tts-timeline.test.mjs`). */
import type { ChapterAudioMeta } from "./api/tts";

export type MetaItem = ChapterAudioMeta["items"][number];

export const MAX_JUMP: number;

export function timelineTotal(audioDuration: number, metaTotal: number): number;

export function secondPosition(
  currentTime: number,
  options: { exact: boolean; total: number; duration: number },
): number;

export function bytePosition(currentTime: number, duration: number, bytes: number): number;

export function hasByteTable(meta: ChapterAudioMeta): boolean;

export function indexAt(items: MetaItem[], value: number, field: (item: MetaItem) => number): number;

export function cardIndex(options: {
  items: MetaItem[];
  byBytes: boolean;
  bytes: number;
  seconds: number;
  lastIndex: number;
}): number;

export function itemProgress(options: {
  item: MetaItem;
  byBytes: boolean;
  bytes: number;
  seconds: number;
}): number;

export function partAt(item: MetaItem, progress: number): number;

export function partSeconds(item: MetaItem, part: number): number;

export function firstItemAt(items: MetaItem[], from: number): MetaItem | null;
