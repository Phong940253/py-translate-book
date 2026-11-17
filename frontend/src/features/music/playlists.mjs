// Music playlists and the sleep timer: pure helpers, so the page logic can be
// tested without a browser.
//
// A playlist is the track tag list (`moods` in the API) plus locally created
// names that have no track yet.  The old fixed "mood" presets (tập trung / ngủ /
// hành động) are gone: users write their own names.

export const ALL = "all";
export const FAVORITES = "favorites";
export const TRACK_TAGS_KEY = "v2.musicPlaylistNames";

/** Playlist rows for the picker: everything tracks carry + empty custom ones. */
export function collectPlaylists(tracks, customNames = []) {
  const counts = new Map();
  for (const track of tracks || []) {
    for (const name of track.moods || []) {
      const key = String(name).trim();
      if (!key) continue;
      counts.set(key, (counts.get(key) || 0) + 1);
    }
  }
  for (const name of customNames || []) {
    const key = String(name).trim();
    if (key && !counts.has(key)) counts.set(key, 0);
  }
  const rows = [...counts.entries()]
    .map(([name, count]) => ({ id: name, label: name, count }))
    .sort((a, b) => a.label.localeCompare(b.label, "vi"));
  const favorites = (tracks || []).filter((track) => track.favorite).length;
  return [
    { id: ALL, label: "Tất cả", count: (tracks || []).length },
    { id: FAVORITES, label: "Yêu thích", count: favorites },
    ...rows,
  ];
}

export function matchesPlaylist(track, playlist) {
  if (!playlist || playlist === ALL) return true;
  if (playlist === FAVORITES) return Boolean(track.favorite);
  return (track.moods || []).includes(playlist);
}

export function filterTracks(tracks, { query = "", playlist = ALL, sort = "added" } = {}) {
  const needle = String(query || "").trim().toLowerCase();
  let result = (tracks || []).filter((track) => matchesPlaylist(track, playlist));
  if (needle) {
    result = result.filter((track) =>
      `${track.title || ""} ${track.artist || ""}`.toLowerCase().includes(needle),
    );
  }
  if (sort === "title") result = [...result].sort((a, b) => (a.title || "").localeCompare(b.title || "", "vi"));
  else if (sort === "duration") result = [...result].sort((a, b) => (a.duration || 0) - (b.duration || 0));
  else if (sort === "favorites") result = result.filter((track) => track.favorite);
  return result;
}

/** Add or remove one playlist name on a track; returns the new tag list. */
export function toggleTrackPlaylist(track, name, member) {
  const tags = [...(track.moods || [])];
  const key = String(name || "").trim();
  if (!key) return tags;
  const at = tags.indexOf(key);
  if (member && at === -1) tags.push(key);
  if (!member && at !== -1) tags.splice(at, 1);
  return tags;
}

export function parsePlaylistInput(value) {
  return String(value || "")
    .split(",")
    .map((name) => name.trim())
    .filter(Boolean);
}

// --- sleep timer -----------------------------------------------------------

export const SLEEP_OPTIONS = [15, 30, 45, 60, 90, 120];

/** The label on the timer button: the chosen minutes, or nothing when off. */
export function sleepLabel(minutes) {
  return minutes ? `${minutes}p` : "";
}

/** Remaining time as "12:34" (used in the tooltip). */
export function sleepRemaining(until, now = Date.now()) {
  const ms = Math.max(0, Number(until || 0) - now);
  const total = Math.round(ms / 1000);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}
