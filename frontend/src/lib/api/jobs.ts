/**
 * API client — jobs.
 *
 * Part of the frontend API client; `lib/api` re-exports every module so callers
 * keep importing from `../lib/api`.
 */

import { request } from "./http";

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
