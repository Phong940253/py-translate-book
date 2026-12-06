# -*- coding: utf-8 -*-
"""Where things live — the only module allowed to answer that question.

Before this file the project root was recomputed in four modules and the OS
temp/job/cache folders were spelled out at each call site, so a layout change
meant four edits and any one of them could drift (that drift is what made a
"move this folder" fix miss a route).

The rule from here on:

* ``PROJECT_ROOT`` — the checkout, read-only as far as data goes.
* ``DATA_ROOT`` — everything generated: books, cache, jobs, music, images.
  Defaults to ``<project>/var`` and can be moved with ``PYTB_DATA_ROOT``.
* Legacy folders (``<project>/cache``, ``music``, ``webui/jobs``) keep working
  while they exist, because moving the 20 GB TTS store would mean rendering it
  again — the numbers, not the paths, are what matters.
"""

from __future__ import annotations

import os
import shutil

def _find_project_root(start: str) -> str:
    """Walk up to the checkout, wherever this package happens to be installed.

    The domain package lives in ``src/pytb``, so the parent of this file is not
    the root: the marker file is. Falling back to two levels up keeps an
    installed copy working without editing this module.
    """
    here = os.path.dirname(os.path.abspath(start))
    current = here
    for _ in range(6):
        if os.path.isfile(os.path.join(current, "pyproject.toml")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return os.path.dirname(here)


PROJECT_ROOT = _find_project_root(__file__)


def _env_path(name: str, default: str | None = None) -> str | None:
    raw = os.environ.get(name, "").strip()
    return os.path.abspath(raw) if raw else default


# ---------------------------------------------------------------------------
# Code-adjacent, read-only
# ---------------------------------------------------------------------------

CONFIG_PATH = _env_path("PYTB_CONFIG") or os.path.join(PROJECT_ROOT, "config.yaml")
# Built single-page app (cd frontend && npm run build).
DIST = os.path.join(PROJECT_ROOT, "webui", "static", "app")


# ---------------------------------------------------------------------------
# Runtime data
# ---------------------------------------------------------------------------

DATA_ROOT = _env_path("PYTB_DATA_ROOT") or os.path.join(PROJECT_ROOT, "var")


def data_path(*parts: str) -> str:
    return os.path.join(DATA_ROOT, *parts)


def _prefer(explicit_env: str, new: str, legacy: str) -> str:
    """Env override wins, then the new location, then the legacy folder.

    Order matters: an existing legacy folder must keep being used (a 20 GB TTS
    cache cannot be re-rendered just to satisfy a rename), but once the data has
    been copied to the new place the new one takes over.
    """
    chosen = _env_path(explicit_env)
    if chosen:
        return chosen
    if os.path.isdir(new):
        return new
    if legacy and os.path.isdir(legacy):
        return legacy
    return new


# cache/tts holds rendered audio + the SQLite manifest; cache/library.sqlite3 is
# the disposable index.
CACHE_DIR = _prefer("PYTB_CACHE_DIR", data_path("cache"), os.path.join(PROJECT_ROOT, "cache"))
TTS_CACHE_DIR = os.path.join(CACHE_DIR, "tts")
#: Size-first audio packs for offline listening (Opus, ~10 MB per hour). Kept
#: outside ``TTS_CACHE_DIR`` on purpose: every scan and byte range of the 19 GB
#: bundle store assumes the ``<sha>.mp3`` + ``<sha>.json`` layout.
TTS_OFFLINE_DIR = os.path.join(CACHE_DIR, "tts-offline")
LIBRARY_DB_PATH = os.path.join(CACHE_DIR, "library.sqlite3")
READING_STATS_PATH = os.path.join(CACHE_DIR, "reading_stats.json")
#: Accounts and sessions for the WebUI login (see pytb/users.py).
USERS_PATH = os.path.join(CACHE_DIR, "users.json")
#: Cloned read-aloud voices (reference clip + manifest). Deliberately outside
#: ``cache/tts``: clearing the rendered-audio cache must not delete the voices.
VOICES_DIR = _prefer("PYTB_VOICES_DIR", data_path("voices"), None)
#: Local copy of the ONNX TTS graphs. ONNX Runtime refuses an external-data file
#: (``vieneu_backbone_shared.data``) that resolves outside the model directory,
#: and HuggingFace's cache layout does exactly that (two blobs, two folders), so
#: a fresh process could not load the model at all — 415 MB of real files here,
#: dereferenced from the snapshot, is what makes ``Vieneu(onnx_dir=…)`` work.
TTS_MODEL_DIR = _prefer(
    "PYTB_TTS_MODEL_DIR", os.path.join(CACHE_DIR, "models", "vieneu-v3-turbo-onnx"), None
)

#: Published APKs, newest wins: the in-app updater reads ``release.json`` here and
#: downloads the file next to it. Written by ``tools/android/release_manifest.py``
#: (run from the Gradle release hook), never by hand — an APK copied in by hand
#: still works, it just carries no version code and no release notes.
APP_DIR = _prefer("PYTB_APP_DIR", data_path("app"), None)

MUSIC_DIR = _prefer("PYTB_MUSIC_DIR", data_path("music"), os.path.join(PROJECT_ROOT, "music"))
ILLUSTRATION_DIR = _prefer(
    "PYTB_ILLUSTRATION_DIR",
    data_path("images", "generated"),
    os.path.join(PROJECT_ROOT, "images", "generated"),
)
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".svg")

# Library: the source books. ``var/books`` is the home for them; a copy that is
# still sitting in the checkout is scanned too, so dropping a new EPUB next to
# the code can never make it invisible in the library.
BOOKS_DIR = _prefer("PYTB_BOOKS_DIR", data_path("books"), None)


def _has_books(directory: str) -> bool:
    """True when ``directory`` holds at least one EPUB (cheap, non-recursive)."""
    try:
        with os.scandir(directory) as entries:
            return any(entry.name.lower().endswith(".epub") and entry.is_file()
                       for entry in entries)
    except OSError:
        return False


def library_dirs() -> list:
    """Folders the library scans (config ``library.dirs`` overrides)."""
    dirs = [BOOKS_DIR] if _has_books(BOOKS_DIR) else []
    if _has_books(PROJECT_ROOT):
        dirs.append(PROJECT_ROOT)
    return dirs or [PROJECT_ROOT]


def job_dirs() -> tuple:
    """``(current, legacy)`` job record folders.

    Records used to live inside the package (``webui/jobs``), which meant a
    ``pip install`` could copy them and deleting ``webui/`` lost the history.
    ``migrate_jobs()`` copies them across; both are returned so a running server
    that still writes to the legacy folder is not orphaned mid-move.
    """
    current = _env_path("PYTB_JOB_DIR") or data_path("jobs")
    legacy = os.path.join(PROJECT_ROOT, "webui", "jobs")
    return current, legacy


def migrate_jobs() -> int:
    """Copy any job record still in the legacy folder into the new one.

    Copy, never move: a WebUI process that is already running (and loaded the
    old module) keeps writing to the legacy folder, and it must not lose the
    file it just wrote. Idempotent, so it can run on every start.
    """
    current, legacy = job_dirs()
    if os.path.realpath(current) == os.path.realpath(legacy) or not os.path.isdir(legacy):
        return 0
    os.makedirs(current, exist_ok=True)
    copied = 0
    for name in os.listdir(legacy):
        # Never copy `.stop`: a stop request is runtime state, not a record.
        # Copying one resurrects it with its old mtime (`copy2`), and a job that
        # was resumed after that Stop then stops again by itself — the marker
        # reappears under the worker and `stop_requested_now` sees it.
        if not name.endswith((".json", ".log")):
            continue
        target = os.path.join(current, name)
        if os.path.exists(target):
            continue
        try:
            shutil.copy2(os.path.join(legacy, name), target)
            copied += 1
        except OSError:
            continue
    return copied


def ensure_runtime_dirs() -> None:
    """Create the folders a fresh checkout needs (never inside the package)."""
    for path in (DATA_ROOT, CACHE_DIR, os.path.dirname(READING_STATS_PATH),
                 os.path.dirname(USERS_PATH), APP_DIR):
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            pass
