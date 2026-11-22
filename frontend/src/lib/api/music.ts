/**
 * API client — music.
 *
 * Part of the frontend API client; `lib/api` re-exports every module so callers
 * keep importing from `../lib/api`.
 */

import { request } from "./http";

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
