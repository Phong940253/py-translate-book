"""The translation checkpoint file, read by the reader and by pre-render.

``<output>.checkpoint.json`` is written by the translation job once per finished
chapter, so it is both "where the translator is" and the progress signal a
waiting pre-render chapter loop polls. Kept in the domain package because both
sides need it and neither owns it.
"""

from __future__ import annotations

import json


def merge_ranges(ranges) -> list[list[int]]:
    """Sorted, non-overlapping ``[first, last]`` pairs (1-based, inclusive).

    Malformed pairs are skipped: the file sits next to the book and is edited
    by hand often enough.
    """
    pairs = []
    for pair in ranges if isinstance(ranges, (list, tuple)) else ():
        try:
            first, last = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError, KeyError, OverflowError):
            continue
        if 1 <= first <= last:
            pairs.append([first, last])
    merged: list[list[int]] = []
    for first, last in sorted(pairs):
        if merged and first <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], last)
        else:
            merged.append([first, last])
    return merged


def done_ranges(data) -> list[list[int]]:
    """The chapters a raw checkpoint dict says are translated.

    ``done_ranges`` is the truth when present. A file written before it existed
    only has the high-water mark, which vouches for ``from_chapter`` onwards:
    chapters before the run's own start were never part of that run.

    ``last_completed_chapter`` is also the field people lower by hand to have
    the end of a book translated again, so ranges stop there.
    """
    if not isinstance(data, dict):
        return []
    if "done_ranges" in data:
        ranges = merge_ranges(data.get("done_ranges"))
        try:
            last = int(data["last_completed_chapter"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return ranges
        return merge_ranges([[a, min(b, last)] for a, b in ranges])
    try:
        last = int(data.get("last_completed_chapter") or 0)
        first = max(1, int(data.get("from_chapter") or 1))
    except (TypeError, ValueError, OverflowError):
        return []
    return merge_ranges([[first, last]])


def chapter_done(info, chapter: int) -> bool:
    """Is ``chapter`` translated, given a ``checkpoint_info()`` result?"""
    if not info:
        return False
    return any(first <= chapter <= last for first, last in info["done_ranges"])


def checkpoint_info(path: str):
    """``<book>.checkpoint.json`` as ``{last_completed, completed, to_chapter,
    done_ranges}``.

    Returns None when there is no (readable) checkpoint.
    """
    if not path:
        return None
    try:
        with open(f"{path}.checkpoint.json", "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if not isinstance(data, dict):
        return None

    def _int(key):
        try:
            return int(data.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    return {
        "last_completed": _int("last_completed_chapter"),
        "completed": bool(data.get("completed")),
        "to_chapter": _int("to_chapter"),
        "done_ranges": done_ranges(data),
    }
