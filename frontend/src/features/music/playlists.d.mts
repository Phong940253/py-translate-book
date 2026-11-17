// Typings for playlists.mjs (plain JS so node:test can import it directly).

export type PlaylistTrack = {
  id: string;
  title: string;
  artist?: string | null;
  duration?: number | null;
  favorite?: boolean;
  moods?: string[];
};

export type PlaylistRow = { id: string; label: string; count: number };

export const ALL: string;
export const FAVORITES: string;
export const TRACK_TAGS_KEY: string;
export const SLEEP_OPTIONS: number[];

export function collectPlaylists(tracks: PlaylistTrack[], customNames?: string[]): PlaylistRow[];
export function matchesPlaylist(track: PlaylistTrack, playlist: string): boolean;
export function filterTracks<T extends PlaylistTrack>(
  tracks: T[],
  options?: { query?: string; playlist?: string; sort?: string },
): T[];
export function toggleTrackPlaylist(track: PlaylistTrack, name: string, member: boolean): string[];
export function parsePlaylistInput(value: string | null | undefined): string[];
export function sleepLabel(minutes: number | null): string;
export function sleepRemaining(until: number | null, now?: number): string;
