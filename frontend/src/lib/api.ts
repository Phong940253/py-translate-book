export type Track = {
  id: string;
  title: string;
  artist: string;
  duration: number | null;
  source_url: string | null;
  added_at: number | null;
  size: number | null;
  url: string;
  favorite: boolean;
  moods: string[];
};

export type ImportState =
  | "queued"
  | "fetching"
  | "downloading"
  | "processing"
  | "cancelling"
  | "done"
  | "error"
  | "cancelled";

export type ImportJob = {
  id: string;
  url: string;
  state: ImportState;
  progress: number;
  downloaded_bytes: number;
  total_bytes: number;
  speed: number | null;
  eta: number | null;
  title: string;
  error: string | null;
  track: Track | null;
  created_at: number;
  updated_at: number;
};

export type MusicPayload = {
  tracks: Track[];
  import: ImportJob | null;
};

export type LibraryEntry = {
  name: string;
  path: string;
  size_mb: number | null;
  kind: string;
  status: "done" | "partial" | "assumed" | "untranslated";
  label: string;
  /** Chapter progress from the checkpoint file, present for partial outputs. */
  progress?: { chapter: number; total: number; pct: number } | null;
  chapters?: number | null;
  created_at?: number | null;
  modified_at?: number | null;
  /**
   * Reading position *of this file*. The card-level `read` is only the most
   * recently read file of the group, which is why the version picker has to
   * look here: resuming the original at the chapter the translation stopped at
   * is not "continue reading".
   */
  read?: { chapter: number; pct: number; at: number } | null;
  meta?: { title?: string; author?: string; cover?: string };
};

export type LibraryGroup = {
  base_name: string;
  title: string;
  rank: string;
  rank_label: string;
  source: LibraryEntry | null;
  translations: LibraryEntry[];
  entries: LibraryEntry[];
};

export type LibraryPayload = {
  groups: LibraryGroup[];
  stats: Record<string, number>;
  locale: string;
};

export type ReaderChapterMeta = {
  n: number;
  title: string;
};

export type ReaderMeta = {
  path: string;
  title: string;
  author: string | null;
  language: string | null;
  total: number;
  chars: number;
  chapters: ReaderChapterMeta[];
};

export type ReaderState = {
  pos?: {
    v?: number;
    ch?: number;
    path?: string | null;
    off?: number;
    item?: number;
    sc?: number;
    pg?: number;
    /** Percentage through the book, written by the reader (chapter based). */
    pct?: number;
  };
  settings?: Record<string, unknown>;
  [key: string]: unknown;
};

export type ReaderTocNode = {
  title: string;
  n: number | null;
  frag?: string | null;
  children?: ReaderTocNode[];
};

export function readerQuery(path: string, extra: Record<string, string> = {}) {
  const params = new URLSearchParams({ path, ...extra });
  return params.toString();
}

export function getReaderMeta(path: string) {
  return request<ReaderMeta>(`/api/reader/meta?${readerQuery(path)}`);
}

export function getReaderToc(path: string) {
  return request<{ toc: ReaderTocNode[]; landmarks: unknown[]; pages: unknown[] }>(
    `/api/reader/toc?${readerQuery(path)}`,
  );
}

/** `rev` is the sidecar mtime: two devices poll it to notice each other. */
export type ReaderStateSnapshot = ReaderState & { rev?: number };

export function getReaderState(path: string) {
  return request<ReaderStateSnapshot>(`/api/reader/state?${readerQuery(path)}`);
}

export function saveReaderState(path: string, state: ReaderState) {
  return request<{ ok?: boolean; rev?: number }>("/api/reader/state", {
    method: "PUT",
    body: JSON.stringify({ path, state }),
  });
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const response = await fetch(path, {
    headers: isFormData ? init?.headers : { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  const text = await response.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!response.ok) {
    const message =
      body && typeof body === "object" && "error" in body
        ? String((body as { error: unknown }).error)
        : `HTTP ${response.status}`;
    throw new Error(message);
  }
  return body as T;
}

export function getMusic() {
  return request<MusicPayload>("/api/music");
}

export function uploadMusic(file: File) {
  const body = new FormData();
  body.append("file", file);
  return request<{ track: Track }>("/api/music/upload", {
    method: "POST",
    headers: {},
    body,
  });
}

export function updateTrack(id: string, patch: Partial<Pick<Track, "title" | "artist" | "favorite" | "moods">>) {
  return request<{ track: Track }>(`/api/music/${id}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export function bulkDeleteTracks(ids: string[]) {
  return request<{ deleted: number }>("/api/music/bulk-delete", {
    method: "POST",
    body: JSON.stringify({ ids }),
  });
}

export function startImport(url: string, playlist = false) {
  return request<{ job: ImportJob }>("/api/music/import", {
    method: "POST",
    body: JSON.stringify({ url, playlist }),
  });
}

export function getImport(jobId: string) {
  return request<{ job: ImportJob }>(`/api/music/import/${jobId}`);
}

export function cancelImport(jobId: string) {
  return request<{ job: ImportJob }>(`/api/music/import/${jobId}`, {
    method: "DELETE",
  });
}

export function deleteTrack(id: string) {
  return request<{ ok: true }>(`/api/music/${id}`, { method: "DELETE" });
}

export type LibraryCard = {
  book_id: string;
  base_name: string;
  title: string;
  rank: string;
  source: LibraryEntry | null;
  translations: LibraryEntry[];
  entries: LibraryEntry[];
  preferred: LibraryEntry | null;
  audio: { chapters: number; bytes: number };
  read: { chapter: number; pct: number; at: number; path: string } | null;
  duplicate: boolean;
};

export type LibraryFacets = {
  all: number;
  done: number;
  partial: number;
  assumed: number;
  untranslated: number;
  audio: number;
};

export type LibraryItemsPayload = {
  items: LibraryCard[];
  total: number;
  page: number;
  per_page: number;
  pages: number;
  facets: LibraryFacets;
  stats: Record<string, number>;
  scanning: boolean;
  indexing?: boolean;
  locale: string;
};

export type LibraryBookChapter = {
  n: number;
  title: string;
  chars: number;
  audio: { pieces: number; bytes: number } | null;
};

export type LibraryBookDetail = {
  book_id: string;
  title: string;
  base_name: string;
  rank: string;
  entries: LibraryEntry[];
  chapters: LibraryBookChapter[];
  audio: { chapters: number; bytes: number };
  read: LibraryCard["read"];
  jobs: Array<{
    id: string;
    status: string;
    created_at: number | null;
    from_chapter: number | null;
    to_chapter: number | null;
    last_completed: number | null;
    total_chapters: number | null;
    engine: string | null;
    model: string | null;
    error: string | null;
  }>;
};

export type LibraryCollection = { id: number; name: string; count: number };

export type LibrarySearchHit = {
  book_id: string;
  path: string;
  title: string;
  chapter: number;
  chapter_title: string;
  snippet: string;
  hits: number;
};

export type LibrarySearchPayload = {
  query: string;
  state: "unknown" | "running" | "done" | "error";
  scanned: number;
  total: number;
  hits: number;
  error: string | null;
  results: LibrarySearchHit[];
};

export type LibraryQuery = {
  q?: string;
  status?: string;
  sort?: string;
  page?: number;
  perPage?: number;
  collection?: number | null;
  audio?: boolean;
};

export function getLibraryItems(params: LibraryQuery = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.status) search.set("status", params.status);
  if (params.sort) search.set("sort", params.sort);
  if (params.page && params.page > 1) search.set("page", String(params.page));
  if (params.perPage) search.set("per_page", String(params.perPage));
  if (params.collection != null) search.set("collection", String(params.collection));
  if (params.audio) search.set("audio", "1");
  const query = search.toString();
  return request<LibraryItemsPayload>(`/api/library/items${query ? `?${query}` : ""}`);
}

export function scanLibrary() {
  return request<{ started: boolean; state: string }>("/api/library/scan", { method: "POST" });
}

export type ReadingStatsPayload = {
  days: Record<string, number>;
  books: Record<string, { title: string; seconds: number; chapters: number; lastReadAt: number }>;
  devices: number;
  updated: number;
};

export function getReadingStatsRemote() {
  return request<ReadingStatsPayload>("/api/reading/stats");
}

export function syncReadingStats(body: {
  device: string;
  days: Record<string, number>;
  books: Record<string, { title: string; seconds: number; chapters: number; lastReadAt: number }>;
}) {
  return request<ReadingStatsPayload>("/api/reading/sync", { method: "POST", body: JSON.stringify(body) });
}

export function getLibraryStatus() {
  return request<{ scanning: boolean; scanned_at: number; error: string | null; stats: Record<string, number> }>(
    "/api/library/status",
  );
}

export function getContinueReading(limit = 6) {
  return request<{ items: LibraryCard[] }>(`/api/library/continue?limit=${limit}`);
}

export function getLibraryBook(bookId: string) {
  return request<LibraryBookDetail>(`/api/library/books/${encodeURIComponent(bookId)}`);
}

export function getCollections() {
  return request<{ collections: LibraryCollection[] }>("/api/library/collections");
}

export function createCollection(name: string) {
  return request<{ collection: { id: number; name: string }; collections: LibraryCollection[] }>(
    "/api/library/collections",
    { method: "POST", body: JSON.stringify({ name }) },
  );
}

export function deleteCollection(collectionId: number) {
  return request<{ collections: LibraryCollection[] }>(`/api/library/collections/${collectionId}`, {
    method: "DELETE",
  });
}

export function setCollectionBooks(collectionId: number, bookIds: string[], add = true) {
  return request<{ changed: number; collections: LibraryCollection[] }>(
    `/api/library/collections/${collectionId}/books`,
    { method: "POST", body: JSON.stringify({ book_ids: bookIds, add }) },
  );
}

export function searchLibrary(q: string) {
  return request<LibrarySearchPayload>(`/api/library/search?q=${encodeURIComponent(q)}`);
}

export function getLibrary(refresh = false, withChapters = false) {
  const params = new URLSearchParams();
  if (refresh) params.set("refresh", "1");
  if (withChapters) params.set("chapters", "1");
  const query = params.toString();
  return request<LibraryPayload>(`/api/library${query ? `?${query}` : ""}`);
}

export type JobStatus = "queued" | "running" | "done" | "error" | "stopped" | "interrupted";

export type JobParams = {
  engine?: string;
  input?: string;
  output?: string;
  config_path?: string;
  from_chapter?: number | null;
  to_chapter?: number | null;
  from_lang?: string;
  to_lang?: string;
  description?: string | null;
  model?: string | null;
  openai_batch?: boolean;
  reset_checkpoint?: boolean;
  disable_resume?: boolean;
  tts_disk_cache?: boolean;
  tts_voice?: string | null;
  // Allowed pre-cache window (chapter numbers); blank = the whole book.
  tts_precache_from?: number | null;
  tts_precache_to?: number | null;
  global_rules_path?: string | null;
  segment_max_chars?: number | null;
  segment_max_segments?: number | null;
};

export type JobProgress = {
  total_chapters?: number;
  current_chapter?: number | null;
  current_title?: string;
  last_completed?: number;
  index?: number;
  total?: number;
  chunk_index?: number;
  chunk_total?: number;
  done?: boolean;
  api?: { calls?: number; total_ms?: number; last_ms?: number; avg_ms?: number };
  current_chunk?: {
    chapter?: number;
    index?: number;
    source?: string;
    translated?: string;
    /** Exactly what was sent to the model for this request (numbered text). */
    payload?: string;
    /** Raw answer the model returned for the latest attempt. */
    answer?: string;
    status?: string;
    attempt?: number;
    error?: string;
    diff?: { lines?: Array<{ kind: string; parts?: Array<{ op: string; text: string }> }>; added_words?: number; removed_words?: number };
    structure?: Record<string, unknown>;
  };
  [key: string]: unknown;
};

export type Job = {
  id: string;
  created_at: number;
  status: JobStatus;
  /** True when params.output exists on disk (a stopped job keeps a partial one). */
  output_exists?: boolean;
  params: JobParams;
  progress: JobProgress;
  result: Record<string, unknown> | null;
  error: string | null;
  stop_requested: boolean;
};

export type ProviderInfo = {
  name: string;
  type: string;
  has_key: boolean;
  needs_key: boolean;
  ready: boolean;
  base_url: string;
  model: string;
  show_base: boolean;
  models_text: string;
  has_models: boolean;
  removable: boolean;
};

export type KeysPayload = {
  providers: ProviderInfo[];
  model_suggestions: Record<string, string[]>;
  engine_missing: string[];
  config_path: string;
};

export type ConfigField = {
  path: string;
  kind: "int" | "float" | "bool" | "str" | "text";
  value: unknown;
  extra: { min?: number; max?: number; step?: number; rows?: number };
  label: string;
  label_text: string;
};

export type ConfigGroup = {
  label: string;
  label_text: string;
  fields: ConfigField[];
};

export type SettingsPayload = {
  groups: ConfigGroup[];
  locale: string;
};

export type Illustration = { name: string; url: string };

export type ReaderChapter = {
  n: number;
  title: string;
  items: Array<{ type: "p" | "img"; text?: string; src?: string }>;
  chars: number;
  prev: number | null;
  next: number | null;
  total: number;
};

export type ReaderSearchHit = {
  query: string;
  total: number;
  truncated: boolean;
  chapters: Array<{
    n: number;
    title: string;
    count: number;
    hits: Array<{ off: number; snip: string }>;
  }>;
};

/** One paragraph of an annotation. A highlight selected across paragraphs is
 *  stored as several parts, because the single `quote` cannot be located again
 *  in the re-rendered chapter. */
export type AnnotationPart = {
  item?: number | null;
  quote: string;
  pre?: string;
  post?: string;
};

export type Annotation = {
  id?: string;
  ch: number;
  item?: number | null;
  quote: string;
  pre?: string;
  post?: string;
  parts?: AnnotationPart[];
  color: "yellow" | "green" | "blue" | "pink";
  note?: string;
  created?: number;
  updated?: number;
};

export type TtsVoice = { id: string; label?: string; gender?: string; region?: string };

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

export function getJobs() {
  return request<{ jobs: Job[] }>("/api/jobs");
}

export function createJob(values: Partial<JobParams> & { engine: string; input: string }) {
  return request<{ job: Job }>("/api/jobs", {
    method: "POST",
    body: JSON.stringify(values),
  });
}

export function getJob(id: string) {
  return request<{ job: Job }>(`/api/jobs/${encodeURIComponent(id)}`);
}

export type JobChapterRow = {
  n: number;
  title: string;
  chars: number;
  translated: boolean;
  /** True when this chapter already has a per-chapter log file. */
  has_log?: boolean;
  audio_pieces: number;
  audio_bytes: number;
};

export type JobChapters = {
  job: string;
  status: JobStatus | null;
  total: number;
  from_chapter: number | null;
  to_chapter: number | null;
  last_completed: number;
  voice: string | null;
  book: string;
  error: string | null;
  chapters: JobChapterRow[];
};

export function getJobChapters(id: string) {
  return request<JobChapters>(`/api/jobs/${encodeURIComponent(id)}/chapters`);
}

export type JobChapterLog = {
  job: string;
  chapter: number;
  /** Which file this is: the warning log, or the model's prompt/answer. */
  part: "log" | "io";
  /** False when the chapter has no log file (old job, or nothing logged). */
  present: boolean;
  lines: number;
  chars: number;
  text: string;
};

/**
 * One chapter's own log (chaplog). The job log loses early chapters to its line
 * cap, so this is the only way to see why a specific chapter was retried.
 *
 * `part: "io"` returns the model input/output file instead: the full prompt and
 * the full answer of every request in that chapter, untruncated.
 */
export function getJobChapterLog(id: string, n: number, part: "log" | "io" = "log") {
  const base = `/api/jobs/${encodeURIComponent(id)}/chapters/${n}/log`;
  // The query strings stay out of the literal so the URL contract test
  // (tests/test_links.py) still reads one route shape, not two.
  return request<JobChapterLog>(part === "io" ? `${base}?part=io` : base);
}

export function getJobState(id: string) {
  return request<{ progress: JobProgress; status: JobStatus; result: Record<string, unknown> | null; error: string | null }>(
    `/api/jobs/${encodeURIComponent(id)}/state`,
  );
}

export function stopJob(id: string) {
  return request<{ job: Job }>(`/api/jobs/${encodeURIComponent(id)}/stop`, { method: "POST" });
}

export function resumeJob(id: string) {
  return request<{ job: Job }>(`/api/jobs/${encodeURIComponent(id)}/resume`, { method: "POST" });
}

export function deleteJob(id: string) {
  return request<{ deleted: string }>(`/api/jobs/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function updateJob(id: string, values: Partial<JobParams>) {
  return request<{ job: Job }>(`/api/jobs/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(values),
  });
}

export function getJobRules(id: string, chapter?: number | null) {
  const query = chapter ? `?chapter=${chapter}` : "";
  return request<Record<string, unknown>>(`/api/jobs/${encodeURIComponent(id)}/rules${query}`);
}

export function getKeys() {
  return request<KeysPayload>("/api/config/keys");
}

export function saveKeys(providers: Array<Partial<ProviderInfo> & { name: string }>) {
  return request<KeysPayload>("/api/config/keys", {
    method: "PUT",
    body: JSON.stringify({ providers }),
  });
}

export function addProvider(values: { name: string; base_url: string; api_key?: string; model?: string }) {
  return request<KeysPayload>("/api/config/keys/providers", {
    method: "POST",
    body: JSON.stringify(values),
  });
}

export function removeProvider(id: string) {
  return request<KeysPayload>(`/api/config/keys/providers/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export function fetchModels(engine: string) {
  return request<{ models: string[]; source?: string; error?: string }>(
    `/api/config/models?engine=${encodeURIComponent(engine)}`,
  );
}

export function getSettingsConfig() {
  return request<SettingsPayload>("/api/config/settings");
}

export function saveSettingsConfig(values: Record<string, unknown>) {
  return request<SettingsPayload & { ok: boolean }>("/api/config/settings", {
    method: "PUT",
    body: JSON.stringify({ values }),
  });
}

export function getAdvancedConfig() {
  return request<{ text: string; config_path: string }>("/api/config");
}

export function saveAdvancedConfig(text: string) {
  return request<{ ok: boolean; text: string }>("/api/config", {
    method: "PUT",
    body: JSON.stringify({ text }),
  });
}

export function testDiscord() {
  return request<{ success: boolean }>("/api/config/test-discord", { method: "POST" });
}

export function getIllustrations() {
  return request<{ images: Illustration[]; dir: string }>("/api/illustrations");
}

export function previewBook(path: string, chapter: number, maxChars = 4000) {
  const query = new URLSearchParams({ path, chapter: String(chapter), max_chars: String(maxChars) });
  return request<{ path: string; chapter: number; total: number; shown: number; text: string }>(
    `/api/books/preview?${query.toString()}`,
  );
}

export function getReaderChapter(path: string, n: number) {
  return request<ReaderChapter>(`/api/reader/chapter?${readerQuery(path, { n: String(n) })}`);
}

/**
 * Full-book search. No `max`: the server now returns every occurrence, and the
 * old cap (200 hits, 8 per chapter) hid matches behind "(đã giới hạn)" — on a
 * 900-chapter book a character name has thousands of occurrences and the reader
 * wants all of them. Pass `max` only for a preview.
 */
export function searchReaderBook(path: string, q: string, max?: number) {
  const params: Record<string, string> = { q };
  if (max) params.max = String(max);
  return request<ReaderSearchHit>(`/api/reader/search?${readerQuery(path, params)}`);
}

export function getAnnotations(path: string) {
  return request<{ anns: Annotation[] }>(`/api/reader/annotations?${readerQuery(path)}`);
}

export function createAnnotation(path: string, ann: Annotation) {
  return request<void>("/api/reader/annotations", {
    method: "POST",
    body: JSON.stringify({ path, ann }),
  });
}

export function updateAnnotation(path: string, ann: Annotation) {
  return request<void>("/api/reader/annotations", {
    method: "PUT",
    body: JSON.stringify({ path, ann }),
  });
}

export function deleteAnnotation(path: string, id: string) {
  // The route deletes by query (path + id); there is no /annotations/<id>.
  return request<void>(`/api/reader/annotations?${readerQuery(path, { id })}`, {
    method: "DELETE",
  });
}

export function lookupReaderText(text: string, ctx = "") {
  return request<{ engine?: string; result?: string; error?: string }>(
    "/api/reader/lookup",
    { method: "POST", body: JSON.stringify({ text, ctx }) },
  );
}

export function getTtsStatus() {
  return request<TtsStatus>("/api/tts/voices");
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
  return `/api/tts/chapter-audio?${query.toString()}`;
}

/** Paragraph timing of the same URL; throws-free (a cold chapter answers 409). */
export async function getChapterAudioMeta(
  path: string,
  n: number,
  voice?: string | null,
  from = 0,
): Promise<ChapterAudioMeta | null> {
  const response = await fetch(`${chapterAudioUrl(path, n, voice, from)}&meta=1`);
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
  const response = await fetch("/api/tts", {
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
  const response = await fetch("/api/tts/stream", {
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