"""Rendering one split piece: the model call plus the two guards that keep a
bad take out of the cache.

Lives here rather than in ``engine.py`` so the engine class stays under the
module-size ratchet, and because the guards are the part with the history:
chapter 116 lost "mãi mãi" to a retry that truncated, chapter 151 lost "chưa?"
to a take nobody inspected.
"""
from __future__ import annotations

import logging

from .split import (
    _ends_abruptly,
    _infer_with_cap,
    _MIN_AUDIO_SEC,
    _retry_frame_cap,
    _SILENCE_MIN,
    _SILENCE_SEC_PER_CHAR,
    _spoken_units,
    _suspects_extra_copy,
    _suspiciously_short,
    _take_is_whole,
)


# A cut take is re-rendered this many times. One was not enough: measured over
# 都重生了谁谈恋爱啊 (524 cached chapters), chapters rendered with the single-retry
# rule still carried ~1 cut piece each, because the retry often lands on another
# clipped take and the rule then kept the first clipped one.
_TAKE_RETRIES = 2


def _longer_take_after_a_cut(tts, part: str, voice, sr: float, wav, secs: float):
    """Re-render a take that stopped early and return the best of the takes.

    The longest take that does not repeat the text wins: a take that is still
    clipped but longer holds more of the sentence, which is what the reader
    misses ("… phòng hai" for "… phòng hai trăm lẻ tám").
    """
    best, best_secs = wav, secs
    for _attempt in range(_TAKE_RETRIES):
        alt = _infer_with_cap(tts, part, voice, None)
        alt_sec = float(len(alt)) / sr
        if alt_sec <= best_secs or _suspects_extra_copy(part, alt_sec):
            continue
        best, best_secs = alt, alt_sec
        if _take_is_whole(part, alt, sr):
            break
    if best is not wav:
        logging.info(
            "TTS: piece cut at %.2fs (%.2f s/syllable) - re-rendered to %.2fs: %r",
            secs, secs / max(_spoken_units(part), 1), best_secs, part[:60],
        )
    return best


def render_piece(part: str, voice, tts, sr: float, lock, cache_get, cache_put):
    """Synthesize one split piece → audio samples (list/ndarray).

    Memoized in the piece LRU (so repeated playback re-uses renders); silence
    fallback for text the model cannot read (a 0-frame WAV would stop the
    browser session, a punctuation-only piece would turn into junk speech);
    one retry when the take is a repeat or was cut short.

    ``lock`` serializes calls on one engine instance: playback passes the
    engine's shared lock, a pre-render worker its own slot lock.
    """
    key = (voice, "p", part)
    hit = cache_get(key)
    if hit is not None:
        return hit[0]

    wav = None
    with lock:
        if any(c.isalnum() for c in part):
            wav = tts.infer(part, voice=voice)
            secs = float(len(wav)) / sr
            if secs < _MIN_AUDIO_SEC:
                # Unreadable text → no phonemes → a 0-frame WAV the browser
                # cannot decode (it would stop the session).
                wav = None
            elif _suspects_extra_copy(part, secs):
                # Model occasionally speaks a phrase one time more than the
                # text (free-running copy). A fresh sample almost never
                # repeats the mistake — take it when it's clean, else keep the
                # shorter of the two. Very short clauses need a tight frame
                # budget: the model will happily use a generous cap to speak
                # the same words twice.
                alt = _infer_with_cap(tts, part, voice, _retry_frame_cap(part))
                alt_sec = float(len(alt)) / sr
                # A retry that stops mid-sentence is not a fix for a repeat:
                # it trades a wrong word for a missing one.
                if (_take_is_whole(part, alt, sr)
                        and (not _suspects_extra_copy(part, alt_sec)
                             or len(alt) < len(wav))):
                    wav = alt
            elif _suspiciously_short(part, secs) or _ends_abruptly(wav, sr):
                # The model bailed out early. Nothing above fires for a take
                # that is too SHORT, so without this the clipped audio is
                # cached and the reader loses the end of the sentence for good.
                wav = _longer_take_after_a_cut(tts, part, voice, sr, wav, secs)
    if wav is None:
        # Nothing to pronounce ("……", Chinese, lone "?") → a proportional
        # pause instead of letting the model invent speech. Never cached:
        # zeros rebuild in ~0 ms and an unreadable 6000-char span would
        # otherwise park a hundreds-of-MB silence file on disk.
        import numpy as np

        secs = max(len(part) * _SILENCE_SEC_PER_CHAR, _SILENCE_MIN)
        return np.zeros(int(secs * sr), dtype=np.float32)
    # Cache stores samples (not WAV bytes): size = bytes, ≈4B/sample.
    size = int(getattr(wav, "nbytes", None) or len(wav) * 4)
    cache_put(key, wav, None, size=size)
    return wav
