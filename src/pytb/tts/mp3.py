"""Exact playing time of an MP3 byte range.

The reader places the paragraph highlight by comparing the audio element's
``currentTime`` with the manifest's timeline, so it needs to know how long the
file really is. Neither number the browser offers is usable:

* ``audio.duration`` is an *estimate* for a progressive MP3 (first-frame bitrate
  times the byte count). Measured on one real chapter it read 426 s once and
  366 s on the next load of the same file — a 14 % swing that moves the card by
  a dozen paragraphs.
* the cached ``samples / sr`` timeline is what the synthesiser wrote, and it
  disagrees with what the MP3 encoder produced (measured 494 s claimed vs 426 s
  played on that same chapter).

Walking the MPEG frame headers gives the answer the decoder actually produces,
for a few tenths of a millisecond per paragraph: frame headers are four bytes
and the payload is skipped by its own frame length.
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict

_BITRATES_V1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_BITRATES_V2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
# MPEG version index (bits 19-20 of the header) to sample rates.
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}

_CACHE: "OrderedDict[tuple[str, int, int], float]" = OrderedDict()
_CACHE_LIMIT = 8192
_LOCK = threading.Lock()


def frame_duration(data: bytes) -> float:
    """Seconds of audio in ``data``, counted frame by frame.

    Bytes that do not start a valid header (an ID3 tag, a tag written into the
    stream, a truncated tail) are skipped one at a time, so a damaged file still
    answers as closely as its intact frames allow. Returns ``0.0`` when nothing
    parses — the caller then keeps whatever estimate it already had.
    """
    total = 0
    rate = 0
    index = 0
    size = len(data)
    while index + 4 <= size:
        if data[index] != 0xFF or (data[index + 1] & 0xE0) != 0xE0:
            index += 1
            continue
        second = data[index + 1]
        third = data[index + 2]
        version = (second >> 3) & 3
        layer = (second >> 1) & 3
        bitrate_index = (third >> 4) & 0xF
        rate_index = (third >> 2) & 3
        padding = (third >> 1) & 1
        if version == 1 or layer == 0 or bitrate_index in (0, 15) or rate_index == 3:
            index += 1
            continue
        version_one = version == 3
        bitrate = (_BITRATES_V1 if version_one else _BITRATES_V2)[bitrate_index] * 1000
        sample_rate = _RATES[version][rate_index]
        if layer == 3:
            length = (12 * bitrate // sample_rate + padding) * 4
            samples = 384
        elif layer == 2:
            length = 144 * bitrate // sample_rate + padding
            samples = 1152
        else:
            length = (144 if version_one else 72) * bitrate // sample_rate + padding
            samples = 1152 if version_one else 576
        if length < 4 or index + length > size:
            index += 1
            continue
        total += samples
        rate = rate or sample_rate
        index += length
    return total / rate if total and rate else 0.0


def duration_of(path: str, off: int = 0, length: int | None = None) -> float:
    """Seconds in ``path[off:off + length]``, cached per range.

    One chapter asks for the same ranges on every request (and every seek), so
    the answers are memoised with a bounded LRU: a chapter is a few hundred
    entries, the store has thousands of files, and a re-parse is cheap enough
    that eviction never hurts.
    """
    try:
        stat = os.stat(path)
    except OSError:
        return 0.0
    start = max(0, int(off or 0))
    end = stat.st_size if not length else min(stat.st_size, start + int(length))
    key = (path, start, end)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    try:
        with open(path, "rb") as handle:
            handle.seek(start)
            data = handle.read(max(0, end - start))
    except OSError:
        return 0.0
    seconds = frame_duration(data)
    with _LOCK:
        _CACHE[key] = seconds
        while len(_CACHE) > _CACHE_LIMIT:
            _CACHE.popitem(last=False)
    return seconds
