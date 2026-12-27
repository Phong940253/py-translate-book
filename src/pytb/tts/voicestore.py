"""Custom (cloned) voices: the reference clip we keep, its label, and its id.

The id carries a digest of the *clip*, so re-cloning a name with different audio
produces a new id. The read-aloud cache is keyed by voice id, which means cached
audio of the old voice can never be served for the new one — the alternative
(overwriting the name) silently reads an old reference.

The store knows nothing about the model: enrolment is a callback the caller
supplies (``TTSEngine`` passes ``tts.add_voice``), so every rule here is testable
without ONNX.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import threading
import time
import unicodedata

from .. import paths
from ..epub_utils import replace_with_retry

MANIFEST_NAME = "voices.json"
REF_NAME = "ref.wav"
MANIFEST_VERSION = 1
#: Below this an enrolment has too little voice to copy; above it there is
#: nothing to gain (the model reads at most 8 s of reference anyway).
MIN_SECONDS = 2.0
MAX_SECONDS = 30.0
MAX_BYTES = 25 * 1024 * 1024
LABEL_MAX = 40
_SLUG_MAX = 20
_ID_RE = re.compile(r"^custom-[a-z0-9-]{1,24}-[0-9a-f]{8}$")

#: One manifest change at a time (enrolling takes seconds, so two uploads overlap).
_LOCK = threading.RLock()


class VoiceError(ValueError):
    """A clip or a name the user has to fix (message is shown verbatim)."""


def voices_dir() -> str:
    """Where custom voices live — ``cache/voices``, never inside the audio cache."""
    return paths.VOICES_DIR


def manifest_path() -> str:
    return os.path.join(voices_dir(), MANIFEST_NAME)


def _empty() -> dict:
    return {"version": MANIFEST_VERSION, "voices": {}}


def _read_manifest() -> dict:
    """The stored voices. Raises unless the file is readable or simply absent.

    Changes start from here: taking a failed read for "no voices yet" and
    saving that would drop every voice from the list.
    """
    for attempt in range(1, 6):
        try:
            with open(manifest_path(), encoding="utf-8") as handle:
                data = json.load(handle)
            break
        except FileNotFoundError:
            return _empty()
        except ValueError as exc:
            raise VoiceError("Danh sách giọng (voices.json) bị hỏng.") from exc
        except OSError as exc:      # Windows: caught while the file is swapped
            if attempt == 5:
                raise VoiceError("Không đọc được danh sách giọng, hãy thử lại.") from exc
            time.sleep(0.02 * attempt)
    if not isinstance(data, dict) or not isinstance(data.get("voices"), dict):
        raise VoiceError("Danh sách giọng (voices.json) bị hỏng.")
    data.setdefault("version", MANIFEST_VERSION)
    return data


def _load_manifest() -> dict:
    """For listing only: an unreadable manifest shows no voices."""
    try:
        return _read_manifest()
    except VoiceError:
        return _empty()


def _save_manifest(data: dict) -> None:
    path = manifest_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.part"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
    replace_with_retry(tmp, path)      # atomic: a crash never leaves half a manifest


def _clean_label(label: str) -> str:
    text = " ".join(str(label or "").split())
    if not text:
        raise VoiceError("Chưa đặt tên cho giọng đọc.")
    if len(text) > LABEL_MAX:
        raise VoiceError(f"Tên giọng dài quá {LABEL_MAX} ký tự.")
    return text


def _slug(label: str) -> str:
    """Ascii, url/filename-safe fragment of a display name ("Minh Anh" → minh-anh)."""
    folded = unicodedata.normalize("NFKD", label)
    ascii_text = folded.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return (slug[:_SLUG_MAX].strip("-") or "voice")


def _public(vid: str, item: dict) -> dict:
    """Manifest entry → what the API may show (never an absolute path)."""
    return {
        "id": vid,
        "label": item.get("label") or vid,
        "seconds": round(float(item.get("seconds") or 0.0), 2),
        "sample_rate": int(item.get("sample_rate") or 0),
        "bytes": int(item.get("bytes") or 0),
        "created": int(item.get("created") or 0),
    }


def list_voices() -> list[dict]:
    """Stored voices, A→Z by label."""
    voices = _load_manifest()["voices"]
    items = [_public(vid, item) for vid, item in voices.items() if _ID_RE.match(vid)]
    return sorted(items, key=lambda v: v["label"].lower())


def voice_path(voice_id: str) -> str:
    """Absolute path of the reference clip; raises for an id that is not ours."""
    if not isinstance(voice_id, str) or not _ID_RE.match(voice_id):
        raise VoiceError("Mã giọng không hợp lệ.")
    root = os.path.realpath(voices_dir())
    path = os.path.realpath(os.path.join(root, voice_id, REF_NAME))
    if os.path.commonpath([root, path]) != root:
        raise VoiceError("Mã giọng không hợp lệ.")
    return path


def _normalize(payload: bytes) -> tuple[bytes, float, int]:
    """Decode whatever audio the user sent into the wav we keep.

    Returns ``(wav_bytes, seconds, sample_rate)``. Soundfile (not the filename)
    decides whether the upload is audio at all, so a renamed ``.txt`` is refused.
    """
    if not payload:
        raise VoiceError("File rỗng.")
    if len(payload) > MAX_BYTES:
        raise VoiceError(f"File lớn hơn {MAX_BYTES // (1024 * 1024)} MB.")
    import numpy as np
    import soundfile as sf

    try:
        data, rate = sf.read(io.BytesIO(payload), dtype="float32", always_2d=True)
    except (RuntimeError, ValueError, OSError) as exc:   # LibsndfileError
        raise VoiceError("Không đọc được file audio (hỗ trợ WAV, FLAC, OGG, MP3).") from exc
    if not rate or data.size == 0:
        raise VoiceError("File audio không có dữ liệu.")
    mono = data.mean(axis=1)
    seconds = len(mono) / float(rate)
    if seconds < MIN_SECONDS:
        raise VoiceError(f"Đoạn thu quá ngắn ({seconds:.1f} s) — cần ít nhất {MIN_SECONDS:.0f} s.")
    if seconds > MAX_SECONDS:
        mono = mono[: int(MAX_SECONDS * rate)]
        seconds = MAX_SECONDS
    mono = np.asarray(mono, dtype=np.float32)
    peak = float(np.max(np.abs(mono))) if mono.size else 0.0
    if peak < 1e-3:
        raise VoiceError("Đoạn thu gần như im lặng — không có giọng để sao chép.")
    buffer = io.BytesIO()
    sf.write(buffer, mono, int(rate), format="WAV", subtype="PCM_16")
    return buffer.getvalue(), seconds, int(rate)


def add_voice(label: str, payload: bytes, enroll, unenroll=None) -> dict:
    """Store a clip and enrol it under a new id.

    ``enroll(voice_id, wav_path)`` registers the voice with the model and may
    raise; a failure leaves nothing behind. Re-adding the same clip under the
    same label is a no-op, a different clip under the same label replaces the
    old entry (one voice per label).
    """
    clean = _clean_label(label)
    wav, seconds, rate = _normalize(payload)
    digest = hashlib.blake2b(wav, digest_size=4).hexdigest()
    voice_id = f"custom-{_slug(clean)}-{digest}"

    _read_manifest()        # refuse before the slow enrolment, not after it
    entry = {
        "label": clean,
        "wav": REF_NAME,
        "seconds": round(seconds, 2),
        "sample_rate": rate,
        "bytes": len(wav),
        "created": int(time.time()),
    }
    root = voices_dir()
    folder = os.path.join(root, voice_id)
    is_new = not os.path.isdir(folder)
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, REF_NAME)
    if not (os.path.isfile(target) and os.path.getsize(target) == len(wav)):
        tmp = f"{target}.part"
        with open(tmp, "wb") as handle:
            handle.write(wav)
        os.replace(tmp, target)
    try:
        enroll(voice_id, target)
    except (RuntimeError, ValueError, OSError) as exc:   # model rejected the clip
        if is_new:      # re-adding a stored clip must not delete it on failure
            shutil.rmtree(folder, ignore_errors=True)
        raise VoiceError(f"Không tạo được giọng từ đoạn thu này: {exc}") from exc

    with _LOCK:
        data = _read_manifest()
        replaced = [vid for vid, item in data["voices"].items()
                    if vid != voice_id and item.get("label") == clean]
        for old in replaced:
            data["voices"].pop(old, None)
        data["voices"][voice_id] = entry
        data["version"] = MANIFEST_VERSION
        _save_manifest(data)
    for old in replaced:
        if unenroll is not None:
            try:
                unenroll(old)
            except (KeyError, ValueError, RuntimeError):
                pass
        shutil.rmtree(os.path.join(root, old), ignore_errors=True)
    return _public(voice_id, entry)


def remove_voice(voice_id: str, unenroll=None) -> dict:
    """Forget a voice: unenrol it, delete its clip, drop it from the manifest."""
    with _LOCK:
        data = _read_manifest()
        entry = data["voices"].get(voice_id)
        if entry is None or not _ID_RE.match(voice_id):
            raise VoiceError("Không tìm thấy giọng này.")
        data["voices"].pop(voice_id, None)
        _save_manifest(data)
    shutil.rmtree(os.path.join(voices_dir(), voice_id), ignore_errors=True)
    if unenroll is not None:
        try:
            unenroll(voice_id)
        except (KeyError, ValueError, RuntimeError):
            pass      # the engine may not have it loaded (restart, bad clip)
    return _public(voice_id, entry)
