export type OfflineAudioChapter = { n: number; bytes: number; urls: string[] };

export type OfflineAudioBook = {
  key: string;
  path: string;
  voice: string;
  q: number;
  chapters: OfflineAudioChapter[];
  bytes: number;
  at: number;
  complete: boolean;
};

export type OfflineAudioProgress = {
  key: string;
  done: number;
  total: number;
  bytes: number;
  pct: number;
  building: boolean;
  chaptersDone: number;
  chaptersTotal: number;
};

export type OfflineAudioChapterRef = { url: string; metaUrl: string; q: number };

export const AUDIO_QUALITY: number;
export const AUDIO_QUALITIES: ReadonlyArray<number>;

export function offlineChapterUrl(path: string, n: number, voice?: string | null, q?: number): string;
export function offlineMetaUrl(path: string, n: number, voice?: string | null, q?: number): string;
export function offlineManifestUrl(path: string, voice?: string | null, q?: number): string;
export function offlinePacksUrl(path: string, voice?: string | null, q?: number): string;
export function offlineStatusUrl(path: string, voice?: string | null, q?: number): string;
export function audioKey(path: string, voice?: string | null, q?: number): string;
export function missingBytes(
  manifest: { chapters?: Array<{ n: number; bytes?: number }> } | null,
  chapters?: OfflineAudioChapter[],
): number;
export function downloadProgress(
  manifest: { chapters?: Array<{ n: number }> } | null,
  chapters?: OfflineAudioChapter[],
): { done: number; total: number; pct: number };
export function withChapter(entry: OfflineAudioBook, chapter: OfflineAudioChapter): OfflineAudioBook;
export function hasChapter(entry: OfflineAudioBook | null | undefined, n: number): boolean;
export function chapterUrls(entry: OfflineAudioBook | null | undefined): string[];
export function megabytes(bytes: number): number;

export function readOfflineAudioIndex(): OfflineAudioBook[];
export function useOfflineAudioBooks(): OfflineAudioBook[];
export function useOfflineAudioProgress(): Record<string, OfflineAudioProgress>;
export function offlineAudioChapter(
  path: string,
  n: number,
  voice?: string | null,
  q?: number,
): OfflineAudioChapterRef | null;
export function offlineAudioMetaUrl(
  path: string,
  n: number,
  voice?: string | null,
  q?: number,
): string | null;
export function downloadBookAudio(
  path: string,
  name: string,
  options?: { voice?: string | null; q?: number; from?: number; to?: number; meta?: { total: number } },
): Promise<{ ok: boolean; cancelled?: boolean; error?: string }>;
export function cancelAudioDownload(path: string): void;
export function removeBookAudio(path: string, voice?: string | null, q?: number): Promise<void>;
