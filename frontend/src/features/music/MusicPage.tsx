import { useCallback, useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  AudioLines,
  Clock3,
  Download,
  ListMusic,
  ListPlus,
  Loader2,
  Pause,
  Play,
  Plus,
  Search,
  SkipBack,
  SkipForward,
  Trash2,
  Heart,
  Pencil,
  Repeat,
  Repeat1,
  Volume2,
} from "lucide-react";
import {
  cancelImport,
  bulkDeleteTracks,
  deleteTrack,
  formatBytes,
  formatDuration,
  getMusic,
  updateTrack,
  uploadMusic,
  type ImportJob,
  type Track,
} from "../../lib/api";
import { copy, formatEta } from "../../lib/copy";
import { cn } from "../../lib/cn";
import { ImportDialog } from "./ImportDialog";
import { currentTrack, usePlayerStore } from "./playerStore";
import {
  ALL,
  FAVORITES,
  TRACK_TAGS_KEY,
  collectPlaylists,
  filterTracks,
  parsePlaylistInput,
  toggleTrackPlaylist,
} from "./playlists.mjs";
import { t } from "../../lib/i18n";
import { confirmAction, promptText } from "../../lib/dialog";

const ACTIVE_STATES = new Set(["queued", "fetching", "downloading", "processing", "cancelling"]);

function activeJob(job: ImportJob | null | undefined) {
  return Boolean(job && ACTIVE_STATES.has(job.state));
}

export function MusicPage() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [importOpen, setImportOpen] = useState(false);
  const [notice, setNotice] = useState("");
  const [sort, setSort] = useState("added");
  const [playlist, setPlaylist] = useState(ALL);
  const [customPlaylists, setCustomPlaylists] = useState<string[]>(() => {
    try {
      const raw = JSON.parse(localStorage.getItem(TRACK_TAGS_KEY) || "[]");
      return Array.isArray(raw) ? raw.filter((name) => typeof name === "string") : [];
    } catch {
      return [];
    }
  });
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [playlistFor, setPlaylistFor] = useState<string | null>(null);
  const tracks = usePlayerStore((state) => state.tracks);
  const setTracks = usePlayerStore((state) => state.setTracks);
  const playing = usePlayerStore((state) => state.playing);
  const volume = usePlayerStore((state) => state.volume);
  const loop = usePlayerStore((state) => state.loop);
  const current = usePlayerStore(currentTrack);
  const playTrack = usePlayerStore((state) => state.playTrack);
  const toggle = usePlayerStore((state) => state.toggle);
  const next = usePlayerStore((state) => state.next);
  const prev = usePlayerStore((state) => state.prev);
  const setVolume = usePlayerStore((state) => state.setVolume);
  const setLoop = usePlayerStore((state) => state.setLoop);
  const backgroundMode = usePlayerStore((state) => state.backgroundMode);
  const setBackgroundMode = usePlayerStore((state) => state.setBackgroundMode);
  const toggleBackgroundMode = () => {
    const enabled = !backgroundMode;
    window.dispatchEvent(new CustomEvent("v2-bgm-background-mode", { detail: { enabled } }));
    setBackgroundMode(enabled);
  };
  const removeFromPlayer = usePlayerStore((state) => state.removeTrack);

  const musicQuery = useQuery({
    queryKey: ["music"],
    queryFn: getMusic,
    refetchInterval: (queryState) => (activeJob(queryState.state.data?.import) ? 800 : false),
  });

  const uploadMutation = useMutation({
    mutationFn: uploadMusic,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["music"] });
      setNotice(t("Đã thêm file vào thư viện nhạc."));
    },
    onError: (error) => setNotice(error instanceof Error ? error.message : String(error)),
  });
  const updateMutation = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Parameters<typeof updateTrack>[1] }) => updateTrack(id, patch),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["music"] }),
    onError: (error) => setNotice(error instanceof Error ? error.message : String(error)),
  });
  const bulkDeleteMutation = useMutation({
    mutationFn: bulkDeleteTracks,
    onSuccess: (result) => {
      selectedIds.forEach((id) => removeFromPlayer(id));
      setSelectedIds([]);
      void queryClient.invalidateQueries({ queryKey: ["music"] });
      setNotice(`Đã xoá ${result.deleted} bài.`);
    },
    onError: (error) => setNotice(error instanceof Error ? error.message : String(error)),
  });

  useEffect(() => {
    if (musicQuery.data?.tracks) setTracks(musicQuery.data.tracks);
  }, [musicQuery.data?.tracks, setTracks]);

  const cancelMutation = useMutation({
    mutationFn: (jobId: string) => cancelImport(jobId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["music"] });
      setNotice(t("Đã yêu cầu huỷ."));
    },
    onError: (error) => setNotice(error instanceof Error ? error.message : String(error)),
  });

  const deleteMutation = useMutation({
    mutationFn: (track: Track) => deleteTrack(track.id),
    onSuccess: (_data, track) => {
      removeFromPlayer(track.id);
      void queryClient.invalidateQueries({ queryKey: ["music"] });
      setNotice(t("Đã xoá khỏi thư viện nhạc."));
    },
    onError: (error) => setNotice(error instanceof Error ? error.message : String(error)),
  });

  const playlists = useMemo(
    () => collectPlaylists(tracks, customPlaylists),
    [tracks, customPlaylists],
  );
  const filtered = useMemo(
    () => filterTracks(tracks, { query, playlist, sort }),
    [tracks, query, playlist, sort],
  );

  const rememberPlaylists = (names: string[]) => {
    const unique = [...new Set(names.map((name) => name.trim()).filter(Boolean))];
    setCustomPlaylists(unique);
    try {
      localStorage.setItem(TRACK_TAGS_KEY, JSON.stringify(unique));
    } catch {
      // ignore private mode
    }
  };

  const createPlaylist = async () => {
    const name = await promptText({
      title: t("Playlist mới"),
      label: t("Tên playlist"),
      placeholder: t("Nhiều tên cách nhau bằng dấu phẩy"),
      confirmLabel: t("Tạo"),
    });
    const parsed = parsePlaylistInput(name);
    if (!parsed.length) return;
    rememberPlaylists([...customPlaylists, ...parsed]);
    setPlaylist(parsed[0]);
  };

  const totalMinutes = Math.round(
    tracks.reduce((sum, track) => sum + (track.duration || 0), 0) / 60,
  );
  const job = musicQuery.data?.import;
  const importing = activeJob(job);
  const refreshMusic = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["music"] });
  }, [queryClient]);

  return (
    <div className="space-y-6 pb-10">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <p className="label">Background audio</p>
          <h1 className="page-title mt-2">{copy.music.title}</h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-muted">{copy.music.subtitle}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            className={cn("btn btn-secondary shrink-0", backgroundMode && "border-accent text-accent")}
            onClick={toggleBackgroundMode}
            aria-pressed={backgroundMode}
            title={backgroundMode ? t("Tắt chế độ phát nền tương thích YouTube") : t("Bật chế độ phát nền tương thích YouTube")}
          >
            <AudioLines className="h-4 w-4" />
            {backgroundMode ? t("Phát nền tương thích: bật") : t("Phát nền tương thích")}
          </button>
          <label className="btn btn-secondary shrink-0 cursor-pointer">
            <Plus className="h-4 w-4" /> Thêm file
            <input
              className="sr-only"
              type="file"
              accept="audio/*"
              multiple
              onChange={(event) => {
                Array.from(event.target.files || []).forEach((file) => uploadMutation.mutate(file));
                event.target.value = "";
              }}
            />
          </label>
          <button className="btn btn-primary shrink-0" onClick={() => setImportOpen(true)} disabled={importing}>
            <Download className="h-4 w-4" /> {importing ? "Đang tải…" : copy.music.import}
          </button>
        </div>
      </div>

      {notice ? (
        <div className="flex items-start gap-2 rounded-xl border border-line bg-surface-2 px-4 py-3 text-sm text-muted">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
          <span className="min-w-0 break-words">{notice}</span>
          <button className="ml-auto shrink-0 text-xs font-semibold text-faint hover:text-ink" onClick={() => setNotice("")}>
            Đóng
          </button>
        </div>
      ) : null}

      {activeJob(job) ? <ImportProgress job={job!} onCancel={() => cancelMutation.mutate(job!.id)} canceling={cancelMutation.isPending} /> : null}

      <section className="grid gap-5 lg:grid-cols-[minmax(0,1.15fr)_minmax(20rem,0.85fr)]">
        <div className="card min-w-0 overflow-hidden">
          <div className="flex flex-col gap-3 border-b border-line p-5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-2">
              <ListMusic className="h-5 w-5 text-accent" />
              <h2 className="text-base font-semibold text-ink">{copy.music.library}</h2>
              <span className="rounded-full bg-surface-2 px-2 py-0.5 text-xs text-muted">{tracks.length}</span>
            </div>
            <div className="flex items-center gap-2 text-xs text-faint">
              <Clock3 className="h-3.5 w-3.5" />
              {totalMinutes} phút
            </div>
            <select className="input w-full sm:w-auto" value={sort} onChange={(event) => setSort(event.target.value)} aria-label="Sắp xếp">
              <option value="added">Mới nhất</option>
              <option value="title">{t("Tiêu đề")}</option>
              <option value="duration">{t("Thời lượng")}</option>
              <option value="favorites">{t("Yêu thích")}</option>
            </select>
            <div className="flex w-full items-center gap-2 sm:w-auto">
              <select
                className="input min-w-0 flex-1 sm:w-auto"
                value={playlist}
                onChange={(event) => setPlaylist(event.target.value)}
                aria-label="Playlist"
              >
                {playlists.map((item) => (
                  <option key={item.id} value={item.id}>
                    {t(item.label)} ({item.count})
                  </option>
                ))}
                {playlist !== ALL && !playlists.some((item) => item.id === playlist) ? (
                  <option value={playlist}>{playlist} (0)</option>
                ) : null}
              </select>
              <button type="button" className="btn btn-secondary min-h-9 shrink-0 px-3 text-xs" onClick={createPlaylist}>
                <Plus className="h-3.5 w-3.5" /> Playlist
              </button>
            </div>
          </div>
          {selectedIds.length ? (
            <div className="border-b border-line px-4 py-3">
              <button
                className="btn btn-danger"
                onClick={async () => {
                  const ok = await confirmAction({
                    title: t("Xoá {n} bài đã chọn?", { n: selectedIds.length }),
                    description: t("File nhạc trên máy không bị xoá, chỉ bỏ khỏi thư viện."),
                    confirmLabel: t("Xoá"),
                    danger: true,
                  });
                  if (ok) bulkDeleteMutation.mutate(selectedIds);
                }}
              >
                <Trash2 className="h-4 w-4" /> Xoá đã chọn ({selectedIds.length})
              </button>
            </div>
          ) : null}

          <div className="border-b border-line p-4">
          <div className="flex gap-2">
            <div className="relative min-w-0 flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
              <input
                className="input pl-9"
                type="search"
                placeholder={copy.music.search}
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </div>
          </div>
          </div>

          {musicQuery.isLoading ? (
            <div className="flex items-center gap-3 p-8 text-sm text-muted">
              <Loader2 className="h-4 w-4 animate-spin text-accent" />
              Đang tải thư viện nhạc…
            </div>
          ) : musicQuery.isError ? (
            <div className="p-8 text-sm text-danger">
              {musicQuery.error instanceof Error ? musicQuery.error.message : t("Không tải được thư viện nhạc.")}
            </div>
          ) : !tracks.length ? (
            <div className="p-8 text-center">
              <ListMusic className="mx-auto h-9 w-9 text-faint" />
              <p className="mt-3 text-sm text-muted">{copy.music.empty}</p>
              <button className="btn btn-secondary mt-4" onClick={() => setImportOpen(true)}>
                <Download className="h-4 w-4" /> {copy.music.import}
              </button>
            </div>
          ) : !filtered.length ? (
            <div className="p-8 text-center text-sm text-muted">{copy.music.emptySearch}</div>
          ) : (
            <ul className="divide-y divide-line">
              {filtered.map((track, index) => {
                const selectedTrack = track.id === current?.id;
                const checked = selectedIds.includes(track.id);
                return (
                  <li key={track.id} className={cn("group flex min-w-0 items-center gap-3 px-4 py-3 transition-colors sm:px-5", selectedTrack ? "bg-accent-soft/40" : "hover:bg-surface-2/70")}>
                    <label className="flex h-10 w-10 shrink-0 cursor-pointer items-center justify-center rounded-lg hover:bg-surface-2">
                      <input
                        type="checkbox"
                        className="h-4 w-4 accent-[var(--color-accent)]"
                        checked={checked}
                        onChange={() => setSelectedIds((ids) => checked ? ids.filter((id) => id !== track.id) : [...ids, track.id])}
                        aria-label={`Chọn ${track.title}`}
                      />
                    </label>
                    <span className="hidden w-5 shrink-0 text-center text-xs tabular-nums text-faint sm:block">{index + 1}</span>
                    <button
                      className={cn(
                        "focus-ring flex h-10 w-10 shrink-0 items-center justify-center rounded-full",
                        selectedTrack ? "bg-accent text-accent-ink" : "bg-surface-2 text-muted group-hover:text-ink",
                      )}
                      onClick={() => (selectedTrack ? toggle() : playTrack(track))}
                      aria-label={selectedTrack && playing ? copy.music.pause : copy.music.play}
                    >
                      {selectedTrack && playing ? <Pause className="h-4 w-4" /> : <Play className="ml-0.5 h-4 w-4" />}
                    </button>
                    {/* min-w-24: the row's other controls used to squeeze this
                        to ~6px on a phone, so the title was invisible. */}
                    <button className="min-w-24 flex-1 text-left" onClick={() => playTrack(track)}>
                      <div className={cn("truncate text-sm font-semibold", selectedTrack ? "text-accent" : "text-ink")}>{track.title}</div>
                      <div className="mt-0.5 truncate text-xs text-muted">{track.artist || copy.music.local}</div>
                    </button>
                    <span className="hidden shrink-0 text-xs tabular-nums text-faint sm:block">{formatDuration(track.duration)}</span>
                    <button
                      className={cn("focus-ring hidden shrink-0 rounded-lg p-2 sm:block", track.favorite ? "text-danger" : "text-faint hover:text-danger")}
                      onClick={() => updateMutation.mutate({ id: track.id, patch: { favorite: !track.favorite } })}
                      aria-label={track.favorite ? t("Bỏ yêu thích") : t("Yêu thích")}
                    >
                      <Heart className="h-4 w-4" fill={track.favorite ? "currentColor" : "none"} />
                    </button>
                    <div className="relative">
                      <button
                        className={cn("focus-ring rounded-lg p-2", playlistFor === track.id ? "bg-accent-soft text-accent" : "text-faint hover:text-ink")}
                        onClick={() => setPlaylistFor(playlistFor === track.id ? null : track.id)}
                        aria-haspopup="menu"
                        aria-expanded={playlistFor === track.id}
                        title={t("Thêm vào playlist")}
                        aria-label={`Playlist của ${track.title}`}
                      >
                        <ListPlus className="h-4 w-4" />
                      </button>
                      {playlistFor === track.id ? (
                        <div role="menu" className="absolute right-0 top-full z-40 mt-1 w-52 rounded-xl border border-line bg-surface p-1 shadow-float">
                          <p className="px-2 py-1 text-xs uppercase tracking-wide text-faint">{t("Playlist của bài này")}</p>
                          {playlists.filter((item) => item.id !== ALL && item.id !== FAVORITES).length ? (
                            playlists
                              .filter((item) => item.id !== ALL && item.id !== FAVORITES)
                              .map((item) => {
                                const member = (track.moods || []).includes(item.id);
                                return (
                                  <button
                                    key={item.id}
                                    type="button"
                                    role="menuitemcheckbox"
                                    aria-checked={member}
                                    className={cn(
                                      "flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-left text-xs",
                                      member ? "bg-accent-soft text-accent" : "text-muted hover:bg-surface-2 hover:text-ink",
                                    )}
                                    onClick={() => {
                                      rememberPlaylists([...customPlaylists, item.id]);
                                      updateMutation.mutate({
                                        id: track.id,
                                        patch: { moods: toggleTrackPlaylist(track, item.id, !member) },
                                      });
                                    }}
                                  >
                                    <span className="truncate">{t(item.label)}</span>
                                    <span className="text-xs">{member ? "✓" : item.count}</span>
                                  </button>
                                );
                              })
                          ) : (
                            <p className="px-2 py-2 text-xs text-faint">{t("Chưa có playlist nào.")}</p>
                          )}
                          <button
                            type="button"
                            className="mt-1 flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-xs text-muted hover:bg-surface-2 hover:text-ink"
                            onClick={async () => {
                              const answer = await promptText({
                                title: t("Playlist mới"),
                                label: t("Tên playlist"),
                                confirmLabel: t("Tạo"),
                              });
                              const name = parsePlaylistInput(answer)[0];
                              if (!name) return;
                              rememberPlaylists([...customPlaylists, name]);
                              updateMutation.mutate({
                                id: track.id,
                                patch: { moods: toggleTrackPlaylist(track, name, true) },
                              });
                            }}
                          >
                            <Plus className="h-3 w-3" /> Playlist mới
                          </button>
                        </div>
                      ) : null}
                    </div>
                    <button
                      className="focus-ring rounded-lg p-2 text-faint hover:text-ink"
                      onClick={async () => {
                        const title = await promptText({ title: t("Sửa bài hát"), label: t("Tiêu đề"), defaultValue: track.title, confirmLabel: t("Tiếp") });
                        if (title === null) return;
                        const artist = await promptText({ title: t("Sửa bài hát"), label: t("Nghệ sĩ"), defaultValue: track.artist || "", confirmLabel: t("Tiếp") });
                        if (artist === null) return;
                        const moods = await promptText({
                          title: t("Sửa bài hát"),
                          label: t("Playlist (phân cách bằng dấu phẩy)"),
                          defaultValue: (track.moods || []).join(", "),
                          confirmLabel: t("Lưu"),
                        });
                        if (moods === null) return;
                        updateMutation.mutate({
                          id: track.id,
                          patch: { title, artist, moods: moods.split(",").map((value) => value.trim()).filter(Boolean) },
                        });
                      }}
                      aria-label={t("Sửa metadata")}
                    >
                      <Pencil className="h-4 w-4" />
                    </button>
                    <button
                      className="focus-ring flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-faint opacity-100 hover:bg-danger/10 hover:text-danger sm:opacity-0 sm:group-hover:opacity-100"
                      onClick={async () => {
                        const ok = await confirmAction({
                          title: copy.music.removeConfirm,
                          description: track.title,
                          confirmLabel: copy.music.remove,
                          danger: true,
                        });
                        if (ok) deleteMutation.mutate(track);
                      }}
                      aria-label={copy.music.remove}
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="space-y-5">
          <section className="card min-w-0 overflow-hidden">
            <div className="border-b border-line p-5">
              <p className="label">{copy.music.nowPlaying}</p>
              <h2 className="mt-2 line-clamp-2 text-xl font-bold leading-tight text-ink">
                {current?.title || copy.music.nothingPlaying}
              </h2>
              <p className="mt-1 truncate text-sm text-muted">{current ? (current.artist || copy.music.local) : copy.music.chooseTrack}</p>
            </div>
            <div className="p-5">
              <div className="flex items-center justify-center gap-5">
                <button className="focus-ring rounded-full p-2 text-muted hover:bg-surface-2 hover:text-ink" onClick={prev} disabled={!tracks.length} aria-label={copy.music.prev}>
                  <SkipBack className="h-5 w-5" />
                </button>
                <button
                  className="focus-ring flex h-16 w-16 items-center justify-center rounded-full bg-accent text-accent-ink shadow-lg shadow-accent/20 transition hover:brightness-110 disabled:opacity-40"
                  onClick={toggle}
                  disabled={!tracks.length}
                  aria-label={playing ? copy.music.pause : copy.music.play}
                >
                  {playing ? <Pause className="h-7 w-7" /> : <Play className="ml-1 h-7 w-7" />}
                </button>
                <button className="focus-ring rounded-full p-2 text-muted hover:bg-surface-2 hover:text-ink" onClick={next} disabled={!tracks.length} aria-label={copy.music.next}>
                  <SkipForward className="h-5 w-5" />
                </button>
              </div>

              <div className="mt-6 space-y-4">
                <label className="block">
                  <span className="flex items-center justify-between text-xs text-muted">
                    <span className="flex items-center gap-1.5"><Volume2 className="h-3.5 w-3.5" /> {copy.music.volume}</span>
                    <span className="tabular-nums">{Math.round(volume * 100)}%</span>
                  </span>
                  <input
                    className="mt-2 h-1.5 w-full accent-[var(--color-accent)]"
                    type="range"
                    min="0"
                    max="100"
                    value={Math.round(volume * 100)}
                    onChange={(event) => setVolume(Number(event.target.value) / 100)}
                  />
                </label>
                <button
                  className={cn(
                    "focus-ring flex w-full items-center justify-between rounded-xl border px-3 py-2 text-sm font-medium",
                    loop !== "off" ? "border-accent/30 bg-accent-soft text-accent" : "border-line bg-surface-2 text-muted",
                  )}
                  onClick={() => setLoop(loop === "off" ? "one" : loop === "one" ? "all" : "off")}
                  aria-pressed={loop !== "off"}
                >
                  <span className="flex items-center gap-2">
                    {loop === "one" ? <Repeat1 className="h-4 w-4" /> : <Repeat className="h-4 w-4" />}
                    {loop === "one" ? t("Lặp bài") : loop === "all" ? t("Lặp tất cả") : t("Tắt lặp")}
                  </span>
                  <span className={cn("h-2.5 w-2.5 rounded-full", loop !== "off" ? "bg-accent" : "bg-faint")} />
                </button>
              </div>
            </div>
          </section>

          {current?.source_url ? (
            <section className="card p-5">
              <p className="label">{copy.music.source}</p>
              <a className="mt-2 block truncate text-sm text-accent hover:underline" href={current.source_url} target="_blank" rel="noreferrer">
                {current.source_url}
              </a>
              {current.size ? <p className="mt-2 text-xs text-faint">{formatBytes(current.size)}</p> : null}
            </section>
          ) : null}
        </div>
      </section>

      <ImportDialog
        open={importOpen}
        onOpenChange={setImportOpen}
        onImported={refreshMusic}
        onStarted={refreshMusic}
      />
    </div>
  );
}

function ImportProgress({
  job,
  onCancel,
  canceling,
}: {
  job: ImportJob;
  onCancel: () => void;
  canceling: boolean;
}) {
  return (
    <div className="card border-accent/25 bg-accent-soft/30 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <Loader2 className="h-5 w-5 shrink-0 animate-spin text-accent" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold text-ink">
            {job.title || job.url}
          </p>
          <p className="mt-0.5 text-xs text-muted">
            {job.state === "processing" ? t("Đang chuyển sang MP3…") : t("Đang tải từ YouTube…")}
            {job.eta ? ` · còn ${formatEta(job.eta)}` : ""}
          </p>
        </div>
        <span className="text-xs tabular-nums text-accent">{Math.round(job.progress)}%</span>
        <button className="btn btn-danger min-h-9 px-3 text-xs" onClick={onCancel} disabled={canceling || job.state === "cancelling"}>
          {canceling ? t("Đang huỷ…") : copy.music.cancel}
        </button>
      </div>
      <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-surface-3">
        <div className="h-full rounded-full bg-accent transition-[width] duration-300" style={{ width: `${job.progress}%` }} />
      </div>
    </div>
  );
}
