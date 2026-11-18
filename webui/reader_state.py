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


def update_state(path: str, patch: dict) -> int:
    """Merge ``patch`` into the sidecar and return the new revision.

    The PUT used to write the whole blob the browser had loaded, so a device with
    a stale copy (a phone left open for an hour) silently reverted whatever the
    other device saved in the meantime. A PUT now carries only the keys its owner
    actually owns — ``pos`` and ``settings`` — and everything else survives.
    """
    if not isinstance(patch, dict):
        raise ValueError("state object is required")
    with _STATE_LOCK:
        current = load_state(path)
        for key, value in patch.items():
            if key == "rev":
                continue
            current[key] = value
        save_state(path, current)
        return state_rev(path)


def load_state(path: str) -> dict:
    try:
        with open(state_path_for(path), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path: str, data: dict) -> None:
    raw = json.dumps(data, ensure_ascii=False)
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


