"""The annotations sidecar (``<book>.ann.json``): highlights and notes."""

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
from webui.reader_state import _atomic_write
from webui.sidecar import read_json

# The NCX/XHTML navigation files are XML; html.parser handles them fine (we only
# read structure) but warns loudly. lxml itself is available for the OPF.

# --------------------------------------------------------------------------
# Annotations sidecar (<book>.ann.json): highlights + notes
# --------------------------------------------------------------------------

_ANN_COLORS = ("yellow", "green", "blue", "pink")
_ANN_MAX = 2000
_ANN_FILE_MAX = 2 * 1024 * 1024
_QUOTE_MAX = 500
# A selection can span several paragraphs; it is stored as one part per block
# (`parts`), because a single offset into the container cannot be located again
# after the chapter is re-rendered. The top-level `quote` then only carries the
# display text, so it gets its own allowance.
_PARTS_MAX = 24
_PARTS_QUOTE_MAX = 4000
_NOTE_MAX = 2000
_CTX_MAX = 80
# Read-modify-write of the annotations list is serialized process-wide: two
# quick saves (color tweak + note edit) would otherwise drop one of them.
_ANN_LOCK = threading.Lock()


def ann_path_for(path: str) -> str:
    return os.path.splitext(path)[0] + ".ann.json"


def load_anns(path: str, *, for_write: bool = False) -> list:
    """The saved annotations, ``[]`` when there are none.

    Raises ``SidecarUnreadable`` instead of answering ``[]`` for a file that is
    only locked: the next save would replace every highlight with the new one.
    """
    data = read_json(ann_path_for(path), (dict, list), for_write=for_write)
    if isinstance(data, dict):
        data = data.get("anns")
    if not isinstance(data, list):
        return []
    return [ann for ann in data if isinstance(ann, dict)]


def save_anns(path: str, anns: list) -> None:
    if len(anns) > _ANN_MAX:
        raise ValueError("too many annotations")
    raw = json.dumps({"v": 1, "anns": anns}, ensure_ascii=False)
    if len(raw.encode("utf-8")) > _ANN_FILE_MAX:
        raise ValueError("annotations too large")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    _atomic_write(ann_path_for(path), raw)


def _ann_parts(raw) -> list:
    """Normalized `parts` (one quote per paragraph) or [] for a legacy note."""
    if not isinstance(raw, list):
        return []
    parts = []
    for part in raw[:_PARTS_MAX]:
        if not isinstance(part, dict):
            continue
        quote = part.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            continue

        def ctx(key):
            value = part.get(key)
            return value[:_CTX_MAX] if isinstance(value, str) and value else ""

        item = part.get("item")
        if not isinstance(item, int) or isinstance(item, bool) or item < 0:
            item = None
        parts.append({"item": item, "quote": quote.strip()[:_QUOTE_MAX], "pre": ctx("pre"), "post": ctx("post")})
    return parts


def ann_validate(ann, *, total: int) -> dict:
    """Normalized annotation copy (raises ValueError with a clean message)."""
    if not isinstance(ann, dict):
        raise ValueError("annotation object is required")
    parts = _ann_parts(ann.get("parts"))
    quote = ann.get("quote")
    if not parts:
        if not isinstance(quote, str) or not quote.strip():
            raise ValueError("quote is required")
        if len(quote) > _QUOTE_MAX:
            raise ValueError(f"quote too long (max {_QUOTE_MAX})")
    ch = ann.get("ch")
    if not isinstance(ch, int) or isinstance(ch, bool) or not (1 <= ch <= total):
        raise ValueError(f"ch must be between 1 and {total}")
    color = ann.get("color", "yellow")
    if color not in _ANN_COLORS:
        raise ValueError("bad color")
    note = ann.get("note", "")
    if not isinstance(note, str):
        note = ""
    item = ann.get("item")
    if not isinstance(item, int) or isinstance(item, bool) or item < 0:
        item = None

    def ctx(key):
        v = ann.get(key)
        return v[:_CTX_MAX] if isinstance(v, str) and v else ""

    out = {
        "quote": quote.strip()[:_QUOTE_MAX] if isinstance(quote, str) and quote.strip() else "",
        "ch": ch,
        "color": color,
        "note": note[:_NOTE_MAX],
        "item": item,
        "pre": ctx("pre"),
        "post": ctx("post"),
    }
    if parts:
        joined = "\n".join(part["quote"] for part in parts)
        out["parts"] = parts
        out["quote"] = joined[:_PARTS_QUOTE_MAX]
        # Keep the legacy fields pointing at the first/last paragraph so an
        # older client (or a fallback lookup) still has something usable.
        out["item"] = parts[0]["item"]
        out["pre"] = parts[0]["pre"]
        out["post"] = parts[-1]["post"]
    if isinstance(ann.get("id"), str) and ann["id"]:
        out["id"] = ann["id"][:32]
    return out


