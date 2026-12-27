import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AudioLines, Loader2, Mic, Play, Square, Trash2, Upload } from "lucide-react";
import {
  addCustomVoice,
  deleteCustomVoice,
  getCustomVoices,
  getTtsStatus,
  synthesizeTts,
  type CustomVoice,
} from "../../lib/api";
import { confirmAction } from "../../lib/dialog";
import { useToast, errorMessage } from "../../lib/toast";
import { t } from "../../lib/i18n";
import { cn } from "../../lib/cn";
import {
  MAX_CLIP_SECONDS,
  MIN_CLIP_SECONDS,
  PREVIEW_TEXT,
  clipError,
  formatCreated,
  formatSeconds,
  nameError,
  sortVoices,
} from "./voiceClip.mjs";

/** The clip's own length, read by the browser before anything is uploaded. */
function useClipDuration(file: File | null) {
  const [seconds, setSeconds] = useState<number | null>(null);
  useEffect(() => {
    if (!file) {
      setSeconds(null);
      return;
    }
    const url = URL.createObjectURL(file);
    const probe = new Audio();
    probe.preload = "metadata";
    const settle = (value: number | null) => setSeconds(value);
    probe.addEventListener("loadedmetadata", () =>
      settle(Number.isFinite(probe.duration) ? probe.duration : null));
    probe.addEventListener("error", () => settle(null));
    probe.src = url;
    return () => {
      probe.src = "";
      URL.revokeObjectURL(url);
    };
  }, [file]);
  return seconds;
}

function ClipForm({ disabled, engineError, onCreated }: {
  disabled: boolean;
  engineError?: string | null;
  onCreated: () => void;
}) {
  const toast = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const seconds = useClipDuration(file);
  const add = useMutation({
    mutationFn: () => addCustomVoice(file as File, name.trim()),
    onSuccess: (data) => {
      toast.success(t("Đã tạo giọng đọc mới."));
      setFile(null);
      setName("");
      setProblem(null);
      onCreated();
      toast.info(`${data.voice.label} · ${formatSeconds(data.voice.seconds)}`);
    },
    onError: (error) => setProblem(errorMessage(error, t("Không tạo được giọng."))),
  });

  const submit = () => {
    const bad = clipError(file) || nameError(name);
    if (bad) {
      setProblem(bad);
      return;
    }
    if (seconds != null && seconds < MIN_CLIP_SECONDS) {
      setProblem(`Đoạn thu chỉ ${formatSeconds(seconds)} — cần ít nhất ${MIN_CLIP_SECONDS} s.`);
      return;
    }
    setProblem(null);
    add.mutate();
  };

  return (
    <section className="card space-y-4 p-5">
      <div className="flex items-start gap-3">
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-accent-soft text-accent">
          <Mic className="h-5 w-5" />
        </span>
        <div className="min-w-0">
          <h2 className="text-sm font-bold text-ink">{t("Tạo giọng mới")}</h2>
          <p className="mt-1 text-xs text-muted">
            {t("Tải lên một đoạn thu rõ tiếng của giọng bạn muốn dùng. Model sẽ học giọng từ đoạn đó.")}
          </p>
        </div>
      </div>

      <label
        className={cn(
          "focus-within:ring-2 focus-within:ring-accent/40 flex min-h-24 cursor-pointer flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-line bg-surface-2/40 px-4 py-4 text-center text-xs text-muted transition hover:border-accent/50 hover:text-ink",
          disabled ? "pointer-events-none opacity-60" : "",
        )}
      >
        <Upload className="h-5 w-5" />
        {file ? (
          <>
            <span className="max-w-full truncate text-sm font-medium text-ink">{file.name}</span>
            <span>
              {seconds == null
                ? t("Đang đọc thời lượng…")
                : `${formatSeconds(seconds)} · ${Math.round(file.size / 1024)} kB`}
            </span>
          </>
        ) : (
          <>
            <span className="text-sm font-medium text-ink">{t("Chọn file audio")}</span>
            <span>WAV, MP3, FLAC, OGG, M4A · {t("tối đa 25 MB")}</span>
          </>
        )}
        <input
          type="file"
          accept="audio/*,.wav,.mp3,.flac,.ogg,.m4a"
          className="sr-only"
          data-testid="voice-clip-input"
          disabled={disabled}
          onChange={(event) => {
            setFile(event.target.files?.[0] || null);
            setProblem(null);
          }}
        />
      </label>

      <label className="block space-y-1.5">
        <span className="label">{t("Tên giọng")}</span>
        <input
          className="input"
          value={name}
          placeholder={t("Ví dụ: Giọng Minh Anh")}
          data-testid="voice-name-input"
          disabled={disabled}
          onChange={(event) => {
            setName(event.target.value);
            setProblem(null);
          }}
        />
      </label>

      {seconds != null && seconds > MAX_CLIP_SECONDS ? (
        <p className="text-xs text-warning">
          Đoạn thu {formatSeconds(seconds)} — chỉ {MAX_CLIP_SECONDS} s đầu được dùng để học giọng.
        </p>
      ) : null}
      {problem ? <p className="text-xs text-danger" data-testid="voice-form-error">{problem}</p> : null}
      {disabled ? (
        <p className="text-xs text-warning">{t("Model đang nạp — tạo giọng được khi model sẵn sàng.")}</p>
      ) : null}
      {engineError ? (
        // Cloning needs the model warm; on a machine short of memory the load
        // itself fails and hiding that would look like a broken form.
        <p className="text-xs text-danger">{engineError}</p>
      ) : null}

      <button
        className="btn btn-primary w-full"
        onClick={submit}
        disabled={disabled || add.isPending || !file}
        data-testid="voice-create"
      >
        {add.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Mic className="h-4 w-4" />}
        {add.isPending ? t("Đang học giọng…") : t("Tạo giọng")}
      </button>
    </section>
  );
}

function VoiceRow({ voice, onDeleted }: { voice: CustomVoice; onDeleted: () => void }) {
  const toast = useToast();
  const [playing, setPlaying] = useState(false);
  const [busy, setBusy] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const urlRef = useRef("");
  const aliveRef = useRef(true);
  const remove = useMutation({
    mutationFn: () => deleteCustomVoice(voice.id),
    onSuccess: () => {
      toast.success(t("Đã xoá giọng đọc."));
      onDeleted();
    },
    onError: (error) => toast.error(errorMessage(error, t("Không xoá được giọng."))),
  });

  // Leaving the page must not keep a blob playing (or a blob alive).
  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      audioRef.current?.pause();
      if (audioRef.current) audioRef.current.src = "";
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = "";
    };
  }, []);

  const preview = async () => {
    if (playing) {
      audioRef.current?.pause();
      setPlaying(false);
      return;
    }
    setBusy(true);
    try {
      const { blob } = await synthesizeTts(PREVIEW_TEXT, voice.id);
      // The render takes seconds; the page may be gone by the time it lands.
      if (!aliveRef.current) return;
      const audio = audioRef.current ?? new Audio();
      audioRef.current = audio;
      audio.onended = () => setPlaying(false);
      audio.onerror = () => setPlaying(false);
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = URL.createObjectURL(blob);
      audio.src = urlRef.current;
      await audio.play();
      setPlaying(true);
    } catch (error) {
      if (!aliveRef.current) return;
      toast.error(errorMessage(error, t("Không nghe thử được giọng này.")));
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="flex items-center gap-3 px-4 py-3" data-testid="voice-row">
      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-surface-2 text-accent">
        <AudioLines className="h-4 w-4" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-ink">{voice.label}</p>
        <p className="text-xs text-muted">
          {formatSeconds(voice.seconds)} · {formatCreated(voice.created)}
        </p>
      </div>
      <button
        className="btn btn-secondary min-h-9 px-3 text-xs"
        onClick={() => void preview()}
        disabled={busy}
        aria-label={playing ? t("Dừng nghe thử") : t("Nghe thử")}
      >
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : playing ? <Square className="h-4 w-4" /> : <Play className="h-4 w-4" />}
        <span className="hidden sm:inline">{playing ? t("Dừng") : t("Nghe thử")}</span>
      </button>
      <button
        className="btn btn-secondary min-h-9 px-3 text-xs text-danger"
        onClick={async () => {
          const ok = await confirmAction({
            title: t("Xoá giọng đọc?"),
            description: `“${voice.label}” ${t("sẽ không còn trong danh sách giọng. Âm thanh đã đọc bằng giọng này vẫn nằm trong cache.")}`,
            confirmLabel: t("Xoá"),
            danger: true,
          });
          if (ok) remove.mutate();
        }}
        disabled={remove.isPending}
        aria-label={t("Xoá giọng")}
      >
        {remove.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}
      </button>
    </li>
  );
}

export function VoicesPage() {
  const queryClient = useQueryClient();
  const voices = useQuery({ queryKey: ["custom-voices"], queryFn: getCustomVoices });
  const status = useQuery({ queryKey: ["tts-status"], queryFn: getTtsStatus,
    staleTime: 10_000,
    // The form waits for the model; ask until it is loaded.
    refetchInterval: (result) => (result.state.data?.state === "ready" ? false : 3000),
  });
  const ready = status.data?.state === "ready";
  const list = sortVoices(voices.data?.voices ?? []);

  const refresh = () => {
    // Both lists show cloned voices: this page and the reader's voice picker.
    void queryClient.invalidateQueries({ queryKey: ["custom-voices"] });
    void queryClient.invalidateQueries({ queryKey: ["tts-status"] });
  };

  return (
    <div className="space-y-5">
      <header className="space-y-1">
        <h1 className="page-title">{t("Giọng đọc của bạn")}</h1>
        <p className="text-sm text-muted">
          {t("Sao chép giọng từ một đoạn thu ngắn, rồi chọn giọng đó khi đọc sách.")}
        </p>
      </header>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <ClipForm
          disabled={status.data ? !ready : false}
          engineError={status.data?.error}
          onCreated={refresh}
        />

        <section className="card overflow-hidden">
          <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
            <h2 className="text-sm font-bold text-ink">{t("Giọng đã tạo")}</h2>
            <span className="text-xs text-muted">{list.length}</span>
          </div>
          {voices.isLoading ? (
            <div className="space-y-3 p-4" aria-busy="true">
              <div className="h-12 animate-pulse rounded-lg bg-surface-2" />
              <div className="h-12 animate-pulse rounded-lg bg-surface-2" />
            </div>
          ) : list.length ? (
            <ul className="divide-y divide-line" data-testid="voice-list">
              {list.map((voice) => (
                <VoiceRow key={voice.id} voice={voice} onDeleted={refresh} />
              ))}
            </ul>
          ) : (
            <div className="px-4 py-10 text-center text-sm text-muted">
              <p>{t("Chưa có giọng nào.")}</p>
              <p className="mt-1 text-xs">
                {t("Chọn một đoạn thu 5–15 giây, chỉ có một người nói, ít tạp âm.")}
              </p>
            </div>
          )}
        </section>
      </div>

      <section className="card space-y-2 p-5 text-sm text-muted">
        <h2 className="text-sm font-bold text-ink">{t("Cần biết")}</h2>
        <ul className="list-disc space-y-1 pl-5 text-xs">
          <li>{t("Giọng mới xuất hiện trong danh sách giọng của trình đọc ngay sau khi tạo.")}</li>
          <li>{t("Chương đã đọc bằng giọng khác vẫn giữ âm thanh cũ trong cache — đọc lại sẽ dùng giọng mới.")}</li>
          <li>{t("Tạo lại cùng một tên với đoạn thu khác sẽ thay giọng cũ (mã giọng đổi theo đoạn thu).")}</li>
          <li>{t("Chỉ chủ máy tạo và xoá được giọng; người đọc từ xa vẫn chọn được giọng có sẵn.")}</li>
        </ul>
      </section>
    </div>
  );
}
