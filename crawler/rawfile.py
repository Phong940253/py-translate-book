"""Safe writes for a crawl workdir (``raw/NNNN.txt``, ``chapters.json``).

``raw/`` is the source of truth: the EPUB, the checkpoints and the audio cache
are all keyed by the chapter numbers in it. A half-written or missing file
shifts or truncates a chapter silently, so every writer goes through here.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from typing import Callable

IDEO = "\u3000"

# Windows refuses these in file names (":" even creates a hidden alternate
# stream); the full-width twins read the same in a Chinese title.
_FILENAME_MAP = str.maketrans({
    "<": "＜", ">": "＞", ":": "：", '"': "＂", "/": "／",
    "\\": "＼", "|": "｜", "?": "？", "*": "＊",
})
_CONTROL_RE = re.compile(r"[\x00-\x1f]")


def write_text(path: str, text: str) -> None:
    """Write ``text`` so readers see the old file or the new one, never half."""
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(tmp, path)


def write_json(path: str, obj) -> None:
    """Atomic UTF-8 JSON write."""
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def chapter_text(title: str, paragraphs: list[str]) -> str:
    """The ``raw/NNNN.txt`` format: title line, then indented paragraphs."""
    return title + "\n" + "\n".join(IDEO * 2 + p for p in paragraphs) + "\n"


def write_chapter(path: str, title: str, paragraphs: list[str]) -> None:
    """Write one raw chapter atomically."""
    write_text(path, chapter_text(title, paragraphs))


def safe_filename(name: str) -> str:
    """``name`` with the characters Windows forbids made full width."""
    name = _CONTROL_RE.sub("", (name or "").translate(_FILENAME_MAP))
    return name.strip().rstrip(".") or "book"


def rebuild_rawdir(rawdir: str, keep: dict[str, str], texts: dict[str, str],
                   finish: Callable[[], None]) -> str:
    """Replace ``raw/`` by a renumbered copy; return the backup folder.

    ``keep`` maps new file names to the current ones, ``texts`` maps new file
    names to new contents. Renaming in place can overwrite a file that has not
    moved yet and leaves a half-renumbered book when it is interrupted, so the
    new folder is built next to the old one and swapped in whole. ``finish``
    writes the matching ``chapters.json``; if it fails the old folder returns.
    """
    fresh = rawdir + ".new"
    if os.path.isdir(fresh):
        shutil.rmtree(fresh)
    os.makedirs(fresh)
    for name, old in keep.items():
        shutil.copy2(os.path.join(rawdir, old), os.path.join(fresh, name))
    for name, text in texts.items():
        write_text(os.path.join(fresh, name), text)
    base = f"{rawdir}.bak-insert-{time.strftime('%Y%m%d-%H%M%S')}"
    backup, n = base, 1
    while os.path.exists(backup):
        n += 1
        backup = f"{base}-{n}"
    os.rename(rawdir, backup)
    try:
        os.rename(fresh, rawdir)
        finish()
    except BaseException:
        if os.path.isdir(rawdir):
            os.rename(rawdir, fresh)
        os.rename(backup, rawdir)
        raise
    return backup
