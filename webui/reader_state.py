"""The reading-position sidecar (``<book>.reader.json``)."""

import json
import logging
import os
import queue
import re
import sqlite3
import struct
import tempfile
import threading
import time
import urllib.parse
import warnings
import wave
import zipfile
from collections import OrderedDict
from html import unescape as html_unescape

import nh3
from bs4 import BeautifulSoup, Tag
from bs4 import XMLParsedAsHTMLWarning

from webui.books import is_translation_output
from webui.sidecar import read_json

# The NCX/XHTML navigation files are XML; html.parser handles them fine (we only
# read structure) but warns loudly. lxml itself is available for the OPF.

_STATE_MAX_BYTES = 512 * 1024


def state_path_for(path: str) -> str:
    return os.path.splitext(path)[0] + ".reader.json"


_STATE_LOCK = threading.Lock()


def state_rev(path: str) -> int:
    """Cheap change token for the state sidecar (mtime in ns, 0 when absent).

    Two devices read the same sidecar; a client polls this value to notice that
    the other one moved. It costs one ``stat``, never a read.
    """
    try:
        return int(os.stat(state_path_for(path)).st_mtime_ns)
    except OSError:
        return 0


# A list, unlike `pos` and `settings`, cannot be merged by "last writer wins":
# a phone adding a bookmark while the desktop is open would have it deleted by
# the desktop's next position save. Bookmarks carry an id, so they union.
_BOOKMARK_MAX = 300
_BOOKMARK_TEXT = 200


def _whole(value: object) -> int:
    """``value`` as an int, 0 for anything that is not a finite number."""
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _clean_bookmark(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    try:
        ch = int(raw.get("ch"))
    except (TypeError, ValueError, OverflowError):
        return None
    if ch <= 0:
        return None
    item = raw.get("item")
    try:
        item = int(item) if item is not None else None
    except (TypeError, ValueError, OverflowError):
        item = None
    bookmark = {
        "id": str(raw.get("id") or f"{ch}:{item}")[:64],
        "ch": ch,
        "at": _whole(raw.get("at")),
    }
    if item is not None:
        bookmark["item"] = item
    for key, limit in (("note", _BOOKMARK_TEXT), ("quote", _BOOKMARK_TEXT)):
        text = raw.get(key)
        if isinstance(text, str) and text.strip():
            bookmark[key] = text.strip()[:limit]
    try:
        scroll = float(raw.get("sc"))
        if 0 <= scroll <= 1:
            bookmark["sc"] = round(scroll, 4)
    except (TypeError, ValueError):
        pass
    return bookmark


def merge_bookmarks(existing: object, incoming: object) -> list[dict]:
    """Union two bookmark lists by id, newest first.

    A bookmark the request does not mention is kept: the two devices each know
    only their own list, and either one saving its position must not erase the
    other's marks.
    """
    merged: "OrderedDict[str, dict]" = OrderedDict()
    for source in (existing, incoming):
        if not isinstance(source, list):
            continue
        for raw in source[:_BOOKMARK_MAX]:
            bookmark = _clean_bookmark(raw)
            if bookmark and bookmark["id"] not in merged:
                merged[bookmark["id"]] = bookmark
    rows = sorted(merged.values(), key=lambda row: row.get("at") or 0, reverse=True)
    return rows[:_BOOKMARK_MAX]


def _check_patch(patch: dict) -> None:
    """Refuse values the other readers of this file cannot use.

    The library index reads ``pos`` of every book, so one string there used to
    stop indexing altogether; ``Infinity`` is not JSON a browser can parse.
    """
    for key in ("pos", "settings"):
        if patch.get(key) is not None and not isinstance(patch[key], dict):
            raise ValueError(f"{key} must be an object")
    json.dumps(patch, allow_nan=False)


def update_state(path: str, patch: dict) -> int:
    """Merge ``patch`` into the sidecar and return the new revision.

    The PUT used to write the whole blob the browser had loaded, so a device with
    a stale copy (a phone left open for an hour) silently reverted whatever the
    other device saved in the meantime. A PUT now carries only the keys its owner
    actually owns — ``pos`` and ``settings`` — and everything else survives.
    """
    if not isinstance(patch, dict):
        raise ValueError("state object is required")
    _check_patch(patch)
    with _STATE_LOCK:
        current = load_state(path, for_write=True)
        for key, value in patch.items():
            if key == "rev":
                continue
            if key == "bookmarks":
                current[key] = merge_bookmarks(current.get(key), value)
                continue
            if key == "unbookmark":
                # A union merge cannot delete: a bookmark absent from the patch
                # is kept on purpose (the other device may own it), so removal
                # has to be asked for explicitly.
                gone = {str(item)[:64] for item in value} if isinstance(value, list) else set()
                current["bookmarks"] = [
                    row for row in current.get("bookmarks") or []
                    if isinstance(row, dict) and row.get("id") not in gone
                ]
                continue
            current[key] = value
        save_state(path, current)
        return state_rev(path)


def load_state(path: str, *, for_write: bool = False) -> dict:
    """The saved state, ``{}`` when there is none.

    Raises ``SidecarUnreadable`` when the file exists but cannot be read: a
    caller that took that for "empty" would save the emptiness back.
    """
    return read_json(state_path_for(path), dict, for_write=for_write) or {}


def save_state(path: str, data: dict) -> None:
    raw = json.dumps(data, ensure_ascii=False)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if len(raw.encode("utf-8")) > _STATE_MAX_BYTES:
        raise ValueError("reader state too large")
    _atomic_write(state_path_for(path), raw)


def _atomic_write(target: str, raw: str) -> None:
    """Crash-safe JSON write: unique temp file + replace with backoff retries.

    Unique temp name per writer: two concurrent writers (the debounced save
    racing a keepalive flush on unload) used to share one ".part" file, so the
    second os.replace raised FileNotFoundError -> HTTP 500.
    """
    fd, part = tempfile.mkstemp(
        dir=os.path.dirname(os.path.abspath(target)) or ".",
        prefix=".rdstate-",
        suffix=".part",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(raw)
        last: OSError | None = None
        for i in range(6):
            try:
                os.replace(part, target)
                return
            except OSError as e:  # target momentarily locked by a reader/writer
                last = e
                time.sleep(0.05 * (i + 1))
        raise last  # type: ignore[misc]
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass


