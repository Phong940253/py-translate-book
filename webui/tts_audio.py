"""A cached chapter bundle served as one continuous, seekable MP3 source.

Why this exists
===============

Read-aloud used to play one blob per *sentence*: the ``<audio>`` element was
paused, re-pointed and restarted between every sentence. With the screen off,
Android Chrome freezes a hidden page after a few minutes — a page that is only
"playing audio" in the gaps between JS work looks idle, and the freeze lands in
one of those gaps. One continuous source removes the gaps entirely, and the
bundle is an MP3 at ~220 kbps instead of the 48 kHz WAV that
``/api/tts/stream`` delivers (3,5× less radio, which is what the battery pays).

The virtual file
================

Paragraph audio is *appended* to a bundle as the pre-render finishes it, so
byte offsets are not in reading order, and a paragraph may live in the bundle of
whichever chapter rendered it first (repeated lines are shared). Serving a file
as-is would speak the chapter out of order or skip half of it. The stream below
walks the manifest's byte ranges — each in its own file — in reading order and
takes its total size from those ranges, so the URL behaves like a normal
byte-addressable MP3: ``Range: bytes=0-`` gives the whole chapter,
``bytes=5242880-`` gives the tail, and a seek is one more range request.

Nothing is copied to disk and nothing is re-encoded.

``from``
=======

"Read from here" is expressed as a *different virtual file*, not as a client
seek: ``?from=20`` serves the chapter starting at the first paragraph whose
item index is at least 20, and the timing is rebased so that paragraph starts at
0. A seek has to win a race (the element must have metadata, the write must
land, the media must not be reloaded afterwards) and loses it in real browsers —
which looked exactly like "it plays the chapter from the top again". A file that
starts where the reader asked cannot lose.
"""

from __future__ import annotations

import re

from flask import Response, request

_READ_CHUNK = 256 * 1024

# ``bytes=0-`` / ``bytes=100-200`` / ``bytes=-500``. A multi-range request is
# legal HTTP but no browser sends one to a media element; answering it with the
# whole file is harmless and keeps this parser small.
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _items(info: dict, from_index: int | None = None) -> list[dict]:
    """The paragraphs of this virtual file: all of them, or from ``from_index``.

    ``from_index`` is a *document item index* (the reader's numbering). When it
    points past the last bundled paragraph the tail of the chapter is still the
    honest answer, so the last one wins instead of an empty file.
    """
    items = [item for item in info["items"] if int(item.get("len") or 0) > 0]
    if from_index is None or from_index <= 0:
        return items
    for position, item in enumerate(items):
        if int(item["i"]) >= from_index:
            return items[position:]
    return items[-1:] if items else []


def _slices(info: dict, from_index: int | None = None) -> list[tuple[str, int, int]]:
    """``(file, offset, length)`` of every paragraph, in reading order."""
    paths = info["paths"]
    return [(paths[item["file"]], int(item["off"]), int(item["len"]))
            for item in _items(info, from_index)]


def total_bytes(info: dict, from_index: int | None = None) -> int:
    return sum(length for _path, _off, length in _slices(info, from_index))


def parse_range(header: str | None, size: int):
    """``(start, end)`` inclusive, ``None`` for "no range", ``False`` if bad."""
    if not header:
        return None
    match = _RANGE_RE.match(header.strip())
    if not match or size <= 0:
        return False
    first, last = match.group(1), match.group(2)
    if first == "" and last == "":
        return False
    if first == "":                       # suffix range: the last N bytes
        length = int(last)
        if length <= 0:
            return False
        return max(0, size - length), size - 1
    start = int(first)
    end = int(last) if last else size - 1
    if start >= size or end < start:
        return False
    return start, min(end, size - 1)


def iter_bytes(info: dict, start: int, end: int, from_index: int | None = None):
    """Yield the virtual file's bytes from ``start`` to ``end`` inclusive."""
    cursor = 0
    handles: dict[str, object] = {}
    try:
        for path, off, length in _slices(info, from_index):
            block_end = cursor + length
            if block_end <= start:
                cursor = block_end
                continue
            if cursor > end:
                break
            # Where this paragraph starts/ends inside the requested window
            # (``end`` is inclusive, block bounds are exclusive).
            slice_start = max(start, cursor)
            slice_end = min(end + 1, block_end)
            handle = handles.get(path)
            if handle is None:
                handle = handles[path] = open(path, "rb")
            handle.seek(off + (slice_start - cursor))
            remaining = slice_end - slice_start
            while remaining > 0:
                data = handle.read(min(_READ_CHUNK, remaining))
                if not data:
                    return
                remaining -= len(data)
                yield data
            cursor = block_end
    finally:
        for handle in handles.values():
            try:
                handle.close()
            except OSError:
                pass


def media_response(info: dict, from_index: int | None = None) -> Response:
    """The chapter as an ``audio/mpeg`` response that honours Range."""
    size = total_bytes(info, from_index)
    wanted = parse_range(request.headers.get("Range"), size)
    if wanted is False:
        return Response(status=416, headers={
            "Content-Range": f"bytes */{size}",
            "Accept-Ranges": "bytes",
        })
    start, end = wanted if wanted else (0, size - 1)
    status = 206 if wanted else 200
    headers = {
        "Content-Type": "audio/mpeg",
        "Accept-Ranges": "bytes",
        "Content-Length": str(size if not wanted else end - start + 1),
        # A re-rendered chapter changes the bytes under the same URL; the reader
        # is the only client, so let it revalidate instead of caching blindly.
        "Cache-Control": "private, no-cache",
        "X-Content-Type-Options": "nosniff",
    }
    if wanted:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if request.method == "HEAD":
        return Response(status=status, headers=headers)
    return Response(iter_bytes(info, start, end, from_index), status=status,
                    headers=headers)


def meta_payload(info: dict, from_index: int | None = None) -> dict:
    """Paragraph timing for the reader's highlight.

    ``start``/``dur`` are seconds from the beginning of *this* file, and
    ``bstart``/``blen`` are the same boundaries in *bytes*. ``dur`` comes from
    the MP3 frame count when the cache could measure it (``exact``), which is
    the only number that matches what the decoder plays; ``sr``-based samples
    are the fallback, and they can be well away from the file that is served
    (measured: 494 s claimed, 426 s played). ``exact`` is what lets the reader
    use the timeline directly, with no dependence on ``audio.duration``, which
    is only ever an estimate for a progressive MP3.

    ``parts`` keeps the per-sentence ``(start_char, end_char, samples)`` triples
    for the sentence-level highlight; ``total``/``bytes`` describe the same
    slice the audio response serves.
    """
    sr = float(info.get("sr") or 24000)
    items = []
    clock = 0.0
    pushed = 0
    for item in _items(info, from_index):
        parts = [[int(p[0]), int(p[1]), int(p[2])] for p in item.get("parts") or []]
        dur = float(item.get("dur") or 0.0)
        if dur <= 0:
            dur = sum(p[2] for p in parts) / sr if sr else 0.0
        length = int(item.get("len") or 0)
        items.append({
            "i": int(item["i"]),
            "start": round(clock, 3),
            "dur": round(dur, 3),
            "bstart": pushed,
            "blen": length,
            "parts": parts,
        })
        clock += dur
        pushed += length
    return {
        "available": True,
        "exact": bool(info.get("exact")),
        "sr": sr,
        "total": round(clock, 3),
        "bytes": pushed,
        "items": items,
    }
