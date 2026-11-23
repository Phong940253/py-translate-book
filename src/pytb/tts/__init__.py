"""Read-aloud: text splitting, the disk cache, the warm engine and pre-render."""

from . import voicestore
from .cache import TTSChapterCache, _AUDIO_EXT, _CACHE_VER, _INDEX_EXT
from .split import (
    _AUTO_CHARS_FOR_THREE,
    _AUTO_WORKERS_CAP,
    _CHUNK_CHARS,
    _ends_abruptly,
    _PARALLEL_MIN_CHARS,
    _SILENCE_MIN,
    _SILENCE_SEC_PER_CHAR,
    _retry_frame_cap,
    _spoken_units,
    _suspects_extra_copy,
    _suspiciously_short,
    _take_is_whole,
    _to_wav,
)
from .engine import ENGINE, TTSCacheJob, TTSEngine, SynthSlot
from .split import MAX_TEXT, split_for_tts, split_for_tts_seg

__all__ = [
    "ENGINE",
    "MAX_TEXT",
    "SynthSlot",
    "TTSChapterCache",
    "TTSCacheJob",
    "TTSEngine",
    "split_for_tts",
    "split_for_tts_seg",
    "voicestore",
]
