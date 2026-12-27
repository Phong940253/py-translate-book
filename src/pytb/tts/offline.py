"""Size-first audio packs: one small file per chapter, made to be copied.

The online store is 111 kbps mono MP3 — ~43 MB per hour, 7.6 MB per chapter, and
2.7 GB for a 57 hour book. It is that big because it keeps every paragraph as
its own MP3 stream (so ``webui.tts_audio`` can serve byte ranges in reading
order) and because libsndfile's encoder runs at its highest quality. Copying
those bytes to a phone would waste ~4.8x the space for content that is synthetic
speech, so an offline pack is re-encoded once, on the server:

* decode the chapter's paragraph ranges from the bundle (never the whole file:
  libsndfile stops at the first concatenated MPEG stream — asked for 60 s, it
  returned 1.6 s),
* concatenate in reading order,
* encode one continuous Opus stream at 24 kbps (measured: 2.98 MB for a 17.8
  minute chapter, i.e. 10.1 MB/h) — or MP3 at ~46 kbps when ffmpeg is missing.

Because the result is a single CBR stream, the timeline is seconds, not bytes:
the pack's ``items`` carry ``start``/``dur`` and ``exact`` is always true, which
is the branch ``useReaderTts`` already trusts. Nothing here is written into
``paths.TTS_CACHE_DIR``: that store is 19 GB of ``<sha>.mp3`` + ``<sha>.json``
and every scan/range assumes that layout.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading

from .. import paths
from ..epub_utils import replace_with_retry

PACK_VER = 1
QUALITY_DEFAULT = 24
QUALITIES = (24, 32, 48)

_OGG_EXT = ".ogg"
_MP3_EXT = ".mp3"
_META_EXT = ".json"
_PART_EXT = ".part"

#: libsndfile cannot target an Opus bitrate (compression_level is not linear:
#: 0.0 gave 257 kbps, 0.75 gave 70, 0.9 gave 29), so the fallback writes MP3 at
#: the level that measured 45.8 kbps — still 2.3x smaller than the bundle.
_FALLBACK_LEVEL = 0.75
#: No size cap: the packs are the user's own library of audio and they chose to
#: keep it. 0 means "never evict" (``evict_lru`` is a no-op), so a cap has to be
#: asked for explicitly, e.g. by a test or a future per-device quota.
_DEFAULT_MAX_BYTES = 0


def ffmpeg_path() -> str | None:
    """The ffmpeg binary to encode with, or ``None`` (MP3 fallback then)."""
    override = (os.environ.get("PYTB_FFMPEG") or "").strip()
    if override and os.path.isfile(override):
        return override
    return shutil.which("ffmpeg")


def pack_key(book: str, voice: str, ch, kbps: int) -> str:
    """Cache key of one pack; a new voice or quality is a different file."""
    raw = "%s|%s|%s|%s|%s" % (PACK_VER, kbps, voice or "", book or "", int(ch))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _source_id(info: dict) -> str:
    """Which text and audio a pack is made from.

    The key only names the chapter, so without this a chapter that was
    translated or rendered again kept serving its old pack.
    """
    rows = [[int(item["i"]), item.get("h") or "", item["file"],
             int(item.get("off") or 0), int(item.get("len") or 0)]
            for item in info.get("items") or []]
    return hashlib.sha1(json.dumps(rows).encode("utf-8")).hexdigest()


def _is_current(doc: dict, info: dict) -> bool:
    """Was this pack built from ``info``?

    Packs from before ``src`` was stored are compared by their sentence timing
    (character span and sample count), so a good one is not encoded again.
    """
    if doc.get("src"):
        return doc["src"] == _source_id(info)

    def shape(items) -> list:
        return [[int(item["i"]), [list(p) for p in item.get("parts") or []]]
                for item in items or []]

    wanted = [item for item in info.get("items") or [] if int(item.get("len") or 0) > 0]
    return shape(doc.get("items")) == shape(wanted)


def _decode_items(info: dict) -> tuple[list, list[dict]]:
    """Decode every paragraph range into one float32 track, in reading order.

    Returns ``(chunks, timing)`` where ``timing`` has one entry per paragraph:
    ``{"i", "dur", "parts"}``. Repeated lines (the same range inside the same
    bundle) are decoded once — a chapter can repeat a title or a stock phrase.
    """
    import numpy as np
    import soundfile as sf

    chunks = []
    timing = []
    seen = {}
    sr = float(info.get("sr") or 48000)
    for item in info.get("items") or []:
        if int(item.get("len") or 0) <= 0:
            continue
        path = info["paths"][item["file"]]
        spot = (path, int(item["off"]), int(item["len"]))
        data = seen.get(spot)
        if data is None:
            with open(path, "rb") as handle:
                handle.seek(spot[1])
                blob = handle.read(spot[2])
            data, sr = sf.read(io.BytesIO(blob), dtype="float32")
            data = np.nan_to_num(data)
            seen[spot] = data
        chunks.append(data)
        timing.append({
            "i": int(item["i"]),
            "dur": round(float(data.size) / sr, 3),
            "parts": [list(p) for p in item.get("parts") or []],
        })
    return chunks, timing


def _write_wav(audio, sr: float, path: str) -> None:
    import soundfile as sf

    sf.write(path, audio, int(sr), subtype="PCM_16")


def _encode_with_ffmpeg(wav: str, dest: str, kbps: int) -> bool:
    """Encode one continuous Opus stream; ``False`` means "use the fallback"."""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        return False
    # ``-vbr constrained`` is what makes ``-b:a`` a ceiling: with Opus' default
    # VBR the encoder ignores the target on easy signal and overshoots (measured
    # on a steady tone: 43 kbps for a 24 kbps request). The whole point of a pack
    # is a size promise, so the ceiling wins.
    command = [ffmpeg, "-y", "-v", "error", "-i", wav,
               "-c:a", "libopus", "-b:a", "%dk" % int(kbps),
               "-vbr", "constrained", "-ac", "1", "-map_metadata", "-1", dest]
    try:
        subprocess.run(command, check=True, timeout=900,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except (OSError, subprocess.SubprocessError):
        return False
    return os.path.isfile(dest) and os.path.getsize(dest) > 0


def _encode_mp3(audio, sr: float, dest: str) -> bool:
    """Fallback encoder: MP3 via libsndfile (no ffmpeg on the machine)."""
    import soundfile as sf

    try:
        sf.write(dest, audio, int(sr), format="MP3",
                 subtype="MPEG_LAYER_III", compression_level=_FALLBACK_LEVEL)
    except (OSError, RuntimeError, ValueError):
        return False
    return os.path.isfile(dest) and os.path.getsize(dest) > 0


def _playable_seconds(path: str) -> float:
    """Duration of the encoded file as the decoder sees it, or 0 when unknown."""
    import soundfile as sf

    try:
        info = sf.info(path)
    except (OSError, RuntimeError):
        return 0.0
    if not info.samplerate or not info.frames:
        return 0.0
    return float(info.frames) / float(info.samplerate)


def _scale_timeline(timing: list[dict], claimed: float, real: float) -> None:
    """Stretch the paragraph clock onto the file the decoder actually plays.

    The manifest's sample counts are what the synthesiser wrote; the encoder can
    land a few tenths of a percent away. Only a sane ratio is applied (a garbage
    duration must not move the highlight to the end of the chapter).
    """
    if not timing or claimed <= 0 or real <= 0:
        return
    ratio = real / claimed
    if not 0.9 <= ratio <= 1.1:
        return
    clock = 0.0
    for entry in timing:
        entry["start"] = round(clock, 3)
        entry["dur"] = round(entry["dur"] * ratio, 3)
        clock += entry["dur"]
    return


class OfflinePacks:
    """Offline pack builder + inventory on disk (``paths.TTS_OFFLINE_DIR``).

    One pack is ``<root>/<xx>/<sha1>.ogg`` + ``.json`` (timing) and is created
    lazily by ``build``. ``max_bytes`` (0 = unlimited, the default) is enforced
    by ``evict_lru``, and ``keep`` protects the packs of the request being served.
    """

    def __init__(self, root: str | None = None, max_bytes: int = _DEFAULT_MAX_BYTES):
        self.root = root or paths.TTS_OFFLINE_DIR
        self.max_bytes = int(max_bytes)
        self._lock = threading.Lock()
        self._builds: dict[str, threading.Lock] = {}

    # -- paths -------------------------------------------------------------
    def base(self, book: str, voice: str, ch, kbps: int) -> str:
        """``<root>/<xx>/<sha1>`` without a pack extension."""
        key = pack_key(book, voice, ch, kbps)
        return os.path.join(self.root, key[:2], key)

    def meta_path(self, book: str, voice: str, ch, kbps: int) -> str:
        return self.base(book, voice, ch, kbps) + _META_EXT

    def audio_path(self, book: str, voice: str, ch, kbps: int) -> str | None:
        """The pack file that exists for this chapter, or ``None``."""
        base = self.base(book, voice, ch, kbps)
        for ext in (_OGG_EXT, _MP3_EXT):
            if os.path.isfile(base + ext):
                return base + ext
        return None

    def has(self, book: str, voice: str, ch, kbps: int) -> bool:
        return self.audio_path(book, voice, ch, kbps) is not None

    # -- reading -----------------------------------------------------------
    def meta(self, book: str, voice: str, ch, kbps: int) -> dict | None:
        """Timing document of a pack that is already built, else ``None``."""
        try:
            with open(self.meta_path(book, voice, ch, kbps), encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError):
            return None
        if not isinstance(doc, dict) or doc.get("v") != PACK_VER:
            return None
        return doc

    # -- building ----------------------------------------------------------
    def build(self, book: str, voice: str, ch, kbps: int, info: dict) -> dict | None:
        """Return this chapter's pack timing, creating it when missing or outdated.

        ``info`` is the online chapter's timing (``pytb.tts.chapter_audio``), the
        only thing that knows which bundle range holds which paragraph. Returns
        ``None`` when nothing could be encoded — the caller then serves the
        online file instead of failing.
        """
        ready = self._current(book, voice, ch, kbps, info)
        if ready is not None:
            return ready
        key = pack_key(book, voice, ch, kbps)
        with self._lock:
            gate = self._builds.setdefault(key, threading.Lock())
        with gate:
            ready = self._current(book, voice, ch, kbps, info)
            if ready is not None:
                return ready
            return self._build_locked(book, voice, ch, kbps, info)

    def _current(self, book: str, voice: str, ch, kbps: int, info: dict) -> dict | None:
        """The stored pack's timing when it still matches ``info``."""
        doc = self.meta(book, voice, ch, kbps)
        if doc is None or not self.has(book, voice, ch, kbps):
            return None
        return doc if _is_current(doc, info) else None

    def _build_locked(self, book: str, voice: str, ch, kbps: int, info: dict) -> dict | None:
        """Encode one pack from ``info``; caller already holds the chapter gate."""
        import numpy as np

        chunks, timing = _decode_items(info)
        if not chunks:
            return None
        audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
        if audio.size == 0:
            return None
        sr = float(info.get("sr") or 48000)
        base = self.base(book, voice, ch, kbps)
        os.makedirs(os.path.dirname(base), exist_ok=True)
        claimed = sum(entry["dur"] for entry in timing)
        handle, wav = tempfile.mkstemp(suffix=".wav", dir=os.path.dirname(base))
        os.close(handle)
        # ffmpeg picks its muxer from the output *extension*, so the scratch file
        # has to carry one (a bare ".part" fails with "could not find tag for
        # codec opus").
        scratch = [base + _PART_EXT + _OGG_EXT, base + _PART_EXT + _MP3_EXT]
        codec, ext = "", ""
        try:
            _write_wav(audio, sr, wav)
            if _encode_with_ffmpeg(wav, scratch[0], kbps):
                codec, ext = "opus", _OGG_EXT
            elif _encode_mp3(audio, sr, scratch[1]):
                codec, ext = "mp3", _MP3_EXT
            else:
                return None
            replace_with_retry(scratch[0] if ext == _OGG_EXT else scratch[1], base + ext)
            # A rebuild may use the other encoder; ``audio_path`` would go on
            # finding the outdated file.
            other = base + (_MP3_EXT if ext == _OGG_EXT else _OGG_EXT)
            if os.path.isfile(other):
                os.remove(other)
        finally:
            for path in [wav] + scratch:
                try:
                    os.remove(path)
                except OSError:
                    pass
        real = _playable_seconds(base + ext)
        _scale_timeline(timing, claimed, real)
        doc = {
            "v": PACK_VER,
            "q": int(kbps),
            "codec": codec,
            "book": book or "",
            "voice": voice or "",
            "ch": int(ch),
            "file": os.path.basename(base + ext),
            "sr": sr,
            "bytes": os.path.getsize(base + ext),
            "total": round(_total_seconds(timing), 3),
            "exact": True,
            "src": _source_id(info),
            "items": timing,
        }
        _save_json(base + _META_EXT, doc)
        self.evict_lru(keep=(os.path.basename(base + ext), os.path.basename(base + _META_EXT)))
        return doc

    # -- inventory ---------------------------------------------------------
    def inventory(self) -> list[tuple[str, int, float]]:
        """``(path, bytes, mtime)`` of every pack file (meta files skipped).

        This walks a bounded store (``max_bytes`` worth of ~1.6 MB packs), never
        the 19 GB bundle store — see the module docstring.
        """
        rows = []
        for root, _dirs, files in os.walk(self.root):
            for name in files:
                if name.endswith(_META_EXT):
                    continue
                path = os.path.join(root, name)
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                rows.append((path, stat.st_size, stat.st_mtime))
        return rows

    def total_bytes(self) -> int:
        return sum(size for _path, size, _mtime in self.inventory())

    def evict_lru(self, keep=()) -> int:
        """Drop the least recently used packs until ``max_bytes`` holds.

        Returns the number of bytes freed. Recently built or served packs can be
        passed in ``keep`` so a build never deletes what it just wrote.
        """
        if not self.max_bytes:
            return 0
        rows = self.inventory()
        total = sum(size for _path, size, _mtime in rows)
        if total <= self.max_bytes:
            return 0
        freed = 0
        for path, size, _mtime in sorted(rows, key=lambda row: row[2]):
            if total - freed <= self.max_bytes:
                break
            if os.path.basename(path) in keep:
                continue
            try:
                os.remove(path)
                os.remove(os.path.splitext(path)[0] + _META_EXT)
            except OSError:
                continue
            freed += size
        return freed


def _total_seconds(timing: list[dict]) -> float:
    """Total seconds of a pack timeline."""
    return sum(float(entry.get("dur") or 0.0) for entry in timing)


def _save_json(path: str, doc: dict) -> None:
    """Write the timing document atomically (a reader may open it mid-build)."""
    part = path + _PART_EXT
    with open(part, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False)
    replace_with_retry(part, path)


#: Built lazily: importing the module must stay cheap (``pytb`` never imports Flask).
PACKS = OfflinePacks()


def packs_for(root: str | None = None, max_bytes: int | None = None) -> OfflinePacks:
    """An ``OfflinePacks`` for tests or for a configured root."""
    if root is None and max_bytes is None:
        return PACKS
    return OfflinePacks(root, max_bytes if max_bytes is not None else _DEFAULT_MAX_BYTES)
