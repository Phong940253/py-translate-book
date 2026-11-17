// Music playlists (custom, user-named) and the sleep-timer labels.
//
// Reported: the fixed "mọi mood / tập trung / ngủ / hành động" presets were
// pointless and there was no way to build a playlist; the sleep-timer button
// looked identical whether 15, 30 or 60 minutes was armed.
import test from "node:test";
import assert from "node:assert/strict";

const lib = await import("../src/features/music/playlists.mjs");

const tracks = [
  { id: "1", title: "Bài một", artist: "A", duration: 120, favorite: true, moods: ["Thư giãn"] },
  { id: "2", title: "Bài hai", artist: "B", duration: 60, favorite: false, moods: ["Thư giãn", "Đêm khuya"] },
  { id: "3", title: "Bài ba", artist: "C", duration: 90, favorite: false, moods: [] },
];

test("playlist rows come from the tracks, not from fixed presets", () => {
  const rows = lib.collectPlaylists(tracks);
  // Vietnamese collation puts "Đêm khuya" before "Thư giãn".
  assert.deepEqual(rows.map((row) => row.id), [lib.ALL, lib.FAVORITES, "Đêm khuya", "Thư giãn"]);
  assert.equal(rows[0].count, 3);
  assert.equal(rows[1].count, 1);
  assert.equal(rows[3].count, 2);
  assert.equal(rows[2].count, 1);
});

test("an empty custom playlist is listed with zero tracks", () => {
  const rows = lib.collectPlaylists(tracks, ["Chủ nhật", "Thư giãn"]);
  const custom = rows.find((row) => row.id === "Chủ nhật");
  assert.ok(custom, "custom name missing");
  assert.equal(custom.count, 0);
  // Never duplicated against the names that came from tracks.
  assert.equal(rows.filter((row) => row.id === "Thư giãn").length, 1);
});

test("filtering by playlist, favourites and query", () => {
  assert.equal(lib.filterTracks(tracks, { playlist: lib.ALL }).length, 3);
  assert.equal(lib.filterTracks(tracks, { playlist: lib.FAVORITES }).length, 1);
  assert.deepEqual(
    lib.filterTracks(tracks, { playlist: "Thư giãn" }).map((track) => track.id),
    ["1", "2"],
  );
  assert.deepEqual(
    lib.filterTracks(tracks, { query: "hai" }).map((track) => track.id),
    ["2"],
  );
  assert.deepEqual(
    lib.filterTracks(tracks, { playlist: "Thư giãn", query: "một" }).map((track) => track.id),
    ["1"],
  );
});

test("sorting keeps the playlist filter and does not mutate the input", () => {
  const copy = JSON.parse(JSON.stringify(tracks));
  const byDuration = lib.filterTracks(tracks, { sort: "duration" });
  assert.deepEqual(byDuration.map((track) => track.id), ["2", "3", "1"]);
  assert.deepEqual(tracks, copy, "input order must not change");

  const byTitle = lib.filterTracks(tracks, { sort: "title" });
  assert.deepEqual(byTitle.map((track) => track.id), ["3", "2", "1"]);

  const favouritesOnly = lib.filterTracks(tracks, { sort: "favorites" });
  assert.deepEqual(favouritesOnly.map((track) => track.id), ["1"]);
});

test("a track is added to and removed from a playlist", () => {
  const track = tracks[2];
  const added = lib.toggleTrackPlaylist(track, "Chủ nhật", true);
  assert.deepEqual(added, ["Chủ nhật"]);
  assert.deepEqual(lib.toggleTrackPlaylist({ ...track, moods: added }, "Chủ nhật", true), ["Chủ nhật"]);
  assert.deepEqual(lib.toggleTrackPlaylist({ ...track, moods: added }, "Chủ nhật", false), []);
  assert.deepEqual(lib.toggleTrackPlaylist(track, "   ", true), []);
});

test("a typed playlist list is split, trimmed and de-duplicated by the caller", () => {
  assert.deepEqual(lib.parsePlaylistInput(" Thư giãn , Đêm khuya ,, "), ["Thư giãn", "Đêm khuya"]);
  assert.deepEqual(lib.parsePlaylistInput(""), []);
  assert.deepEqual(lib.parsePlaylistInput(null), []);
});

test("the sleep timer shows which duration is armed", () => {
  assert.equal(lib.sleepLabel(null), "");
  assert.equal(lib.sleepLabel(15), "15p");
  assert.equal(lib.sleepLabel(60), "60p");
  // Every option has a distinct label: the old button looked the same in all.
  const labels = lib.SLEEP_OPTIONS.map((minutes) => lib.sleepLabel(minutes));
  assert.equal(new Set(labels).size, lib.SLEEP_OPTIONS.length);
  assert.ok(lib.SLEEP_OPTIONS.includes(30) && lib.SLEEP_OPTIONS.includes(60));
});

test("the sleep countdown is mm:ss and never negative", () => {
  const now = 1_000_000;
  assert.equal(lib.sleepRemaining(now + 90_000, now), "1:30");
  assert.equal(lib.sleepRemaining(now - 5_000, now), "0:00");
  assert.equal(lib.sleepRemaining(null, now), "0:00");
});
