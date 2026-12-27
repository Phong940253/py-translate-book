"""Shared helpers: job records, EPUB validation, library payloads,
reading stats and config payloads. Routes live in ``webui/api/*``."""
"""Flask server for py-translate-book: one JSON API plus the React WebUI.

Run:  python -m webui.app   (or: python webui/app.py)
Open: http://127.0.0.1:5000

The browser app is a Vite/React build in ``webui/static/app``; Flask only
answers JSON, serves book assets and hands out the SPA shell. Rebuild it with
``cd frontend && npm run build`` after touching the frontend.
"""

import copy
import hashlib
import hmac
import io
import ipaddress
import json
import math
import os
import re
import struct
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid

# Allow running as a bare script (python webui/app.py): ensure the project root
# is importable so `from webui.xxx import ...` resolves regardless of CWD.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import (
    Flask,
    abort,
    g,
    jsonify,
    request,
    redirect,
    Response,
    send_file,
    send_from_directory,
    stream_with_context,
)
from werkzeug.serving import WSGIRequestHandler

import pytb.runner as core_runner
from translator import paths
import webui.config_schema as config_schema
from pytb.registry import JobRegistry, LOG_TAIL_LINES, pid_alive
from pytb.config import load_config, mask_config, save_config_text, save_config_dict
from webui import books as book_store
from webui.books import (
    build_library,
    preview_chapter,
    get_cover,
)
from webui.music import music_bp
import webui.reader as reader
import webui.library_db as library_db
import webui.lookup as lookup
import webui.i18n as i18n

from pytb.job import (
    list_supported_engines,
    list_engine_models,
)
from pytb.model_lister import fetch_models

from webui import runtime
from webui.safepaths import _safe_path
from webui.sidecar import read_json
from pytb import paths as data_paths
from pytb import users as user_store


def whole_number(value) -> int:
    """``value`` as an int, 0 for anything that is not a finite number."""
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _reader_folder() -> str | None:
    """Where the current visitor's own notes live; ``None`` for the owner.

    The sidecars next to a book belong to the owner. A signed-in reader used to
    share them, so a guest could move the owner's place or delete a highlight.
    Someone without a session has no folder of their own: guards.py refuses
    their writes, and this one stays empty so they do not read the owner's notes.
    """
    if g.get("role", user_store.OWNER) == user_store.OWNER:
        return None
    user_id = re.sub(r"[^A-Za-z0-9_-]", "_", str((g.get("user") or {}).get("id") or "anonymous"))
    return os.path.join(data_paths.CACHE_DIR, "readers", user_id)


def sidecar_base(path: str) -> str:
    """The book path that names the current visitor's position/notes files."""
    folder = _reader_folder()
    if folder is None:
        return path
    key = os.path.normcase(os.path.realpath(path)).encode("utf-8")
    return os.path.join(folder, hashlib.sha1(key).hexdigest() + ".epub")


def reading_stats_file() -> str:
    """The current visitor's reading-time file."""
    folder = _reader_folder()
    if folder is None:
        return runtime.reading_stats_path()
    return os.path.join(folder, "reading_stats.json")


def _book_image(data: bytes, mime: str, max_age: int) -> Response:
    """An image out of an EPUB, safe to open as a page of its own.

    An SVG opened in a tab runs its scripts with this app's origin, i.e. with
    the owner's rights on the LAN, and the file comes from whoever made the book.
    """
    resp = send_file(io.BytesIO(data), mimetype=mime, max_age=max_age)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if mime == "image/svg+xml":
        resp.headers["Content-Security-Policy"] = (
            "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox")
    return resp


def _live_job(job_id: str):
    """Return the job with a status the UI and the user can trust.

    A subprocess worker writes the job JSON itself, so this process's cached
    Job can still say "running" after the worker died -- which used to make
    Resume answer 409 "cannot resume a running job" for a job the UI already
    showed as errored, and made Delete refuse a dead job.  When no worker of
    this process owns the job, the persisted JSON wins.
    """
    job = runtime.registry().get(job_id)
    if job is None:
        return None
    if not runtime.get("core_runner").job_is_alive(job_id):
        runtime.registry().reload(job_id)
    return job

JOB_STALE_SECS = float(os.environ.get("PYTB_JOB_STALE", "180"))

def _takeover_stale_run(job) -> bool:
    """Relabel a "running" job whose worker is gone as "interrupted".

    Reported: "cannot resume a running job c803063f". The record is written by
    the worker itself, so a server that watched it die — or a second server
    sharing ``webui/jobs`` — keeps reading "running" with nothing behind it and
    Resume answers 409 forever. A record is taken over only when no worker owns
    it: not one of this process's workers, its recorded PID is gone, and both
    the record and the log have been silent for ``JOB_STALE_SECS``.
    """
    if job.status not in ("running", "queued"):
        return False
    if runtime.get("core_runner").job_is_alive(job.id):
        return False
    # From the file: a worker another server started wrote its PID only there.
    meta = runtime.registry().load_meta(job.id) or {}
    if pid_alive(meta.get("worker_pid"), meta.get("worker_started")):
        return False
    if time.time() - runtime.registry().last_activity(job.id) < JOB_STALE_SECS:
        return False
    job.status = "interrupted"
    runtime.registry().save(job)
    return True

def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() not in ("", "0", "false", "no", "off")

def _as_int(value, field: str):
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be an integer") from None

def _chapter_range_error(params: dict) -> str | None:
    """Refuse a range the worker would only reject after the job was created."""
    start, end = params.get("from_chapter"), params.get("to_chapter")
    if start is not None and start < 1:
        return "from_chapter must be >= 1"
    if end is not None and end < 1:
        return "to_chapter must be >= 1"
    if start is not None and end is not None and start > end:
        return "to_chapter must be greater than or equal to from_chapter"
    return None

def _precache_range_error(params: dict) -> str | None:
    """The pre-cache window is optional, but it must not be inverted."""
    start = params.get("tts_precache_from")
    end = params.get("tts_precache_to")
    if start and end and int(end) < int(start):
        return ("tts_precache_to must be greater than or equal to "
                "tts_precache_from")
    return None

def _as_optional_positive_int(value):
    """Optional per-job cap (blank / 0 / bad -> None = use config default)."""
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None

def _job_meta(job_id: str):
    meta = runtime.registry().load_meta(job_id)
    if meta:
        return meta
    job = runtime.registry().get(job_id)
    return job.meta() if job is not None else None

def _job_payload(meta: dict, *, full: bool = True) -> dict:
    """Safe JSON view of a persisted job record.

    ``params`` never contains API keys, but config_path/input/output are useful
    in the job detail page.  The list view drops the potentially large current
    chunk (source + translation) to keep the dashboard light.
    """
    progress = meta.get("progress") or {}
    if not full and isinstance(progress, dict):
        progress = {
            key: value
            for key, value in progress.items()
            if key not in ("current_chunk", "current_chunk_source")
        }
    params = meta.get("params") or {}
    output = str(params.get("output") or "")
    # A job that is stopped/errored still has a partially translated EPUB on
    # disk; the detail page must offer that file to read, not the source book.
    try:
        output_exists = bool(output) and os.path.isfile(output)
    except OSError:
        output_exists = False
    return {
        "id": meta.get("id"),
        "created_at": meta.get("created_at"),
        "status": meta.get("status"),
        "output_exists": output_exists,
        "params": params,
        "progress": progress,
        "result": meta.get("result") if full else None,
        "error": meta.get("error"),
        "stop_requested": bool(meta.get("stop_requested")),
    }

def _validate_epub(path: str) -> str:
    """Absolute EPUB path inside the project root (ValueError otherwise).

    Containment is proved with realpath + commonpath, not a string prefix: a
    sibling folder such as ``.../py-translate-book-old`` must not pass, and
    "..\\" must not walk out.
    """
    try:
        return _safe_path(path, exts=(".epub",), what="path")
    except ValueError as e:
        raise ValueError("invalid path" if "outside" in str(e) or not str(e) else str(e)) from None

def _validate_epub_path(path: str) -> str:
    """Absolute EPUB path inside the project root (400 on anything else)."""
    try:
        return _safe_path(path, exts=(".epub",), what="path")
    except ValueError:
        abort(400, description="invalid path")

def _reader_path() -> str:
    """Validated absolute EPUB path from ``?path=`` (400 on anything else)."""
    return _validate_epub_path(request.args.get("path", ""))

def _reader_doc():
    """Parsed book for an API request, or a JSON error response to return early.

    Usage: ``doc, err = _reader_doc(); if err: return err``.
    """
    return _reader_doc_for(request.args.get("path", ""))

def _reader_doc_for(path: str):
    """Same as ``_reader_doc`` but for a path already read from args/body."""
    try:
        path = _safe_path(path, exts=(".epub",), what="path")
    except ValueError:
        return None, (jsonify({"error": "invalid path"}), 400)
    try:
        return reader.load_book(path), None
    except ValueError as e:
        return None, (jsonify({"error": str(e)}), 400)
    except Exception as e:  # noqa: BLE001 — broken EPUB → clean JSON error
        return None, (jsonify({"error": f"{type(e).__name__}: {e}"}), 422)

def _doc_error_page(message: str, status: int):
    """HTML error body — /api/reader/doc is loaded inside the reader iframe."""
    from markupsafe import escape

    return Response(
        f"<!DOCTYPE html><html><body><p>{escape(message)}</p></body></html>",
        status=status,
        mimetype="text/html",
        headers={"Content-Security-Policy": reader.CHAPTER_CSP},
    )

_STATUS_T = {
    "done": "status.done",
    "partial": "status.partial",
    "assumed": "status.assumed",
    "untranslated": "status.untranslated",
}

_RANK_T = {
    "done": "rank.done",
    "partial": "rank.partial",
    "assumed": "rank.assumed",
    "untranslated": "rank.untranslated",
}

def _entry_payload(e: dict, loc: str, with_meta: bool) -> dict:
    out = {
        "name": e["name"],
        "path": e["path"],
        "size_mb": e.get("size_mb"),
        "kind": e["kind"],
        "status": e["status"],
        "label": i18n.t(loc, _STATUS_T[e["status"]]),
        "progress": e.get("progress"),
        "chapters": e.get("chapters"),
        "created_at": e.get("created_at"),
        "modified_at": e.get("modified_at"),
    }
    if with_meta:
        out["meta"] = e.get("meta") or {}
    return out

def _slim_library(library: dict) -> dict:
    """Strip internal fields (``abs``, raw ``translations`` paths, …) and
    localize the status/rank labels for the current request locale."""
    loc = i18n.resolve_locale(request)
    groups = []
    for g in library["groups"]:
        groups.append(
            {
                "base_name": g["base_name"],
                "title": g["title"],
                "rank": g["rank"],
                "rank_label": i18n.t(loc, _RANK_T[g["rank"]]),
                "source": _entry_payload(g["source"], loc, True) if g["source"] else None,
                "translations": [_entry_payload(e, loc, False) for e in g["translations"]],
                "entries": [_entry_payload(e, loc, True) for e in g["entries"]],
            }
        )
    return {"groups": groups, "stats": library["stats"], "locale": loc}

def _library_ready() -> bool:
    """Kick a background pass when the index is cold or older than a few seconds.

    Positions (reader sidecars) and checkpoints change while the server runs —
    from another device too — so the list refreshes itself instead of only on a
    restart. Returns True while the index is still empty (the caller answers
    "indexing" instead of waiting)."""
    if not runtime.library().status()["scanned_at"]:
        runtime.library().refresh_async()
    else:
        runtime.library().maybe_refresh()
    return runtime.library().empty()

def _library_card_group(card: dict) -> dict:
    """Card → the shape ``_slim_library`` already knows how to localize."""
    return {
        "base_name": card["base_name"],
        "title": card["title"],
        "rank": card["rank"],
        "source": library_db.LibraryIndex.entry_payload(card["source"]),
        "translations": [library_db.LibraryIndex.entry_payload(row)
                         for row in card["translations"]],
        "entries": [library_db.LibraryIndex.entry_payload(row)
                    for row in card["entries"]],
    }

_READING_LOCK = threading.Lock()

def _read_reading_stats(path: str, *, for_write: bool = False) -> dict:
    """Saved reading time; raises ``SidecarUnreadable`` rather than claim "none"."""
    data = read_json(path, dict, for_write=for_write)
    if data is None or not isinstance(data.get("devices"), dict):
        return {"devices": {}}
    return data

def _seconds(value) -> float:
    """Finite seconds; an old file may hold Infinity, which is not valid JSON."""
    try:
        number = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return number if math.isfinite(number) else 0.0

def _merge_reading_devices(devices: dict) -> dict:
    """One aggregate for the whole account, computed from per-device copies.

    Each device re-posts its own totals (idempotent), so summing per-device
    numbers cannot double count the same minute. Days are summed across devices,
    books likewise; chapter maps stay on the device that owns them because a
    visit count cannot be merged without inventing data.
    """
    days: dict[str, float] = {}
    books: dict[str, dict] = {}
    for device in devices.values():
        if not isinstance(device, dict):
            continue
        for key, seconds in (device.get("days") or {}).items():
            value = _seconds(seconds)
            if value > 0:
                days[str(key)] = round(days.get(str(key), 0.0) + value, 1)
        for path, info in (device.get("books") or {}).items():
            if not isinstance(info, dict):
                continue
            seconds = _seconds(info.get("seconds"))
            if seconds <= 0:
                continue
            row = books.setdefault(str(path), {
                "title": str(info.get("title") or path),
                "seconds": 0.0,
                "chapters": 0,
                "lastReadAt": 0,
            })
            row["seconds"] = round(row["seconds"] + seconds, 1)
            row["chapters"] = int(row["chapters"]) + whole_number(info.get("chapters"))
            row["lastReadAt"] = max(int(row["lastReadAt"]), whole_number(info.get("lastReadAt")))
            if info.get("title"):
                row["title"] = str(info["title"])
    return {"days": days, "books": books, "devices": len(devices)}

RESERVED_CONFIG_SECTIONS = {
    "openai", "gemini", "webai",
    "translation", "illustration", "consistency", "discord",
}

def _local_host(url: str) -> bool:
    """True when a base_url points at the local machine (webai proxy, Ollama)."""
    if not url:
        return False
    host = url.split("://")[-1].split("/")[0].split(":")[0].strip("[]").lower()
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1")

def _engine_info(config: dict, engine_name: str) -> dict:
    sec = config.get(engine_name) if isinstance(config, dict) else None
    sec = sec if isinstance(sec, dict) else {}
    ptype = {
        "openai": "openai",
        "gemini": "gemini",
        "webai": "webai",
    }.get(engine_name, sec.get("type") or ("openai_compatible" if sec else "openai"))
    has_key = bool(sec.get("api_key"))
    # openai/gemini always need a key; cloud compatible providers need one,
    # but local endpoints (Ollama, mitmproxy webai) work without a key.
    needs_key = engine_name in ("openai", "gemini") or (
        ptype == "openai_compatible" and not _local_host(sec.get("base_url"))
    )
    return {
        "name": engine_name,
        "type": ptype,
        "has_key": has_key,
        "needs_key": needs_key,
        "ready": (not needs_key) or has_key,
        "base_url": sec.get("base_url", ""),
        "model": sec.get("model", ""),
        "show_base": ptype in ("webai", "openai_compatible"),
    }

def _model_suggestions(config: dict) -> dict:
    return {
        engine: list_engine_models(config, engine)
        for engine in list_supported_engines(config)
    }

def _providers_payload() -> dict:
    cfg = runtime.get("load_config")()
    engines = list_supported_engines(cfg)
    providers = []
    for engine in engines:
        info = _engine_info(cfg, engine)
        sec = cfg.get(engine) if isinstance(cfg, dict) else None
        sec = sec if isinstance(sec, dict) else {}
        raw_models = sec.get("models")
        info["models_text"] = (
            "\n".join(str(model) for model in raw_models)
            if isinstance(raw_models, list)
            else ""
        )
        info["has_models"] = isinstance(raw_models, list) and bool(raw_models)
        info["removable"] = info["type"] == "openai_compatible"
        providers.append(info)
    return {
        "providers": providers,
        "model_suggestions": _model_suggestions(cfg),
        "engine_missing": [p["name"] for p in providers if not p["ready"]],
        "config_path": runtime.default_config_path(),
    }

def _settings_payload(cfg: dict) -> dict:
    loc = i18n.resolve_locale(request)
    groups = config_schema.collect_groups(cfg)
    for group in groups:
        group["label_text"] = i18n.t(loc, group["label"])
        for field in group.get("fields", []):
            field["label_text"] = i18n.t(loc, field["label"])
    return {"groups": groups, "locale": loc}

def yaml_dump(d):
    import yaml

    return yaml.safe_dump(d, allow_unicode=True, sort_keys=False)
