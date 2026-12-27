"""library API routes."""
"""Flask server for py-translate-book: one JSON API plus the React WebUI.

Run:  python -m webui.app   (or: python webui/app.py)
Open: http://127.0.0.1:5000

The browser app is a Vite/React build in ``webui/static/app``; Flask only
answers JSON, serves book assets and hands out the SPA shell. Rebuild it with
``cd frontend && npm run build`` after touching the frontend.
"""

import copy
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
from pytb.registry import JobRegistry, LOG_TAIL_LINES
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

from flask import Blueprint

bp = Blueprint('library', __name__)

#: Days / books one device may report (a browser keeps its own full history).
_SYNC_MAX = 400
from webui.services import reading_stats_file, whole_number
from webui.services import _READING_LOCK, _library_card_group, _library_ready, _merge_reading_devices, _read_reading_stats, _slim_library
from webui import runtime


@bp.route("/api/library")
def api_library():
    """Legacy list: every card, from the index (kept for older clients)."""
    if request.args.get("refresh") == "1":
        runtime.library().refresh_async()
    _library_ready()
    cards = sorted(
        runtime.library().groups(),
        key=lambda card: (library_db._RANK_ORDER.get(card["rank"], 9),
                          (card["title"] or "").casefold()),
    )
    return jsonify(_slim_library({
        "groups": [_library_card_group(card) for card in cards],
        "stats": runtime.library().stats(),
    }))

@bp.get("/api/library/items")
def api_library_items():
    """Server-side list: search, filters, sort and paging in one call.

    The browser used to receive every card and filter the array itself; with
    one card per book that is fine, with collections, full-text search and
    paging it is not.
    """
    indexing = _library_ready()
    collection = request.args.get("collection")
    try:
        collection_id = int(collection) if collection not in (None, "", "all") else None
    except (TypeError, ValueError):
        return jsonify({"error": "collection must be an integer"}), 400
    try:
        page = int(request.args.get("page") or 1)
        per_page = int(request.args.get("per_page") or 24)
    except (TypeError, ValueError):
        return jsonify({"error": "page/per_page must be integers"}), 400
    result = runtime.library().query(
        q=request.args.get("q") or "",
        status=request.args.get("status") or "",
        language=request.args.get("language") or "",
        has_audio=request.args.get("audio") == "1",
        collection=collection_id,
        sort=request.args.get("sort") or "added",
        page=page,
        per_page=per_page,
    )
    result["locale"] = i18n.resolve_locale(request)
    result["indexing"] = indexing
    return jsonify(result)

@bp.post("/api/library/scan")
def api_library_scan():
    """Start a background rescan; returns immediately (the page stays usable)."""
    return jsonify(runtime.library().refresh_async())

@bp.get("/api/library/status")
def api_library_status():
    status = runtime.library().status()
    status["stats"] = runtime.library().stats()
    return jsonify(status)

@bp.get("/api/library/continue")
def api_library_continue():
    """Cards with a reader position, most recently read first."""
    _library_ready()
    try:
        limit = int(request.args.get("limit") or 6)
    except (TypeError, ValueError):
        limit = 6
    return jsonify({"items": runtime.library().continue_reading(limit)})

@bp.get("/api/reading/stats")
def api_reading_stats():
    """Reading time merged from every device that synced (localStorage is per browser)."""
    with _READING_LOCK:
        data = _read_reading_stats(reading_stats_file())
    merged = _merge_reading_devices(data.get("devices") or {})
    merged["updated"] = data.get("updated") or 0
    return jsonify(merged)

@bp.post("/api/reading/sync")
def api_reading_sync():
    """Replace this device's totals, then answer with the merged ones."""
    payload = request.get_json(silent=True) or {}
    device = str(payload.get("device") or "").strip()[:64]
    if not device:
        return jsonify({"error": "device required"}), 400
    days = payload.get("days") if isinstance(payload.get("days"), dict) else {}
    books = payload.get("books") if isinstance(payload.get("books"), dict) else {}
    clean_days = {}
    # The newest entries win the cap: the browser sends its days oldest first, so
    # cutting the tail stopped the statistics after 400 days of reading.
    for key, seconds in sorted(days.items(), reverse=True)[:_SYNC_MAX]:
        try:
            value = float(seconds)
        except (TypeError, ValueError):
            continue
        if 0 < value < math.inf:
            clean_days[str(key)[:10]] = round(value, 1)
    clean_books = {}
    recent = sorted(
        ((path, info) for path, info in books.items() if isinstance(info, dict)),
        key=lambda item: whole_number(item[1].get("lastReadAt")), reverse=True)
    for path, info in recent[:_SYNC_MAX]:
        try:
            seconds = float(info.get("seconds") or 0)
        except (TypeError, ValueError):
            continue
        if not 0 < seconds < math.inf:
            continue
        clean_books[str(path)] = {
            "title": str(info.get("title") or path)[:300],
            "seconds": round(seconds, 1),
            "chapters": whole_number(info.get("chapters")),
            "lastReadAt": whole_number(info.get("lastReadAt")),
        }

    target = reading_stats_file()
    with _READING_LOCK:
        data = _read_reading_stats(target, for_write=True)
        devices = data.get("devices") or {}
        devices[device] = {"days": clean_days, "books": clean_books, "updated": time.time()}
        data = {"devices": devices, "updated": int(time.time())}
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        os.replace(tmp, target)
    merged = _merge_reading_devices(devices)
    merged["updated"] = data["updated"]
    return jsonify(merged)

@bp.get("/api/library/books/<book_id>")
def api_library_book(book_id: str):
    _library_ready()
    detail = runtime.library().detail(book_id)
    if detail is None:
        return jsonify({"error": "book not found"}), 404
    # Cheap when nothing changed; re-reads the list when the book did.
    runtime.library().ensure_chapters(book_id)
    return jsonify(runtime.library().detail(book_id) or detail)

@bp.get("/api/library/collections")
def api_library_collections():
    return jsonify({"collections": runtime.library().collections()})

@bp.post("/api/library/collections")
def api_library_collection_create():
    payload = request.get_json(silent=True) or {}
    try:
        created = runtime.library().create_collection(str(payload.get("name") or ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"collection": created, "collections": runtime.library().collections()}), 201

@bp.delete("/api/library/collections/<int:collection_id>")
def api_library_collection_delete(collection_id: int):
    runtime.library().delete_collection(collection_id)
    return jsonify({"collections": runtime.library().collections()})

@bp.post("/api/library/collections/<int:collection_id>/books")
def api_library_collection_books(collection_id: int):
    payload = request.get_json(silent=True) or {}
    book_ids = payload.get("book_ids") or []
    if not isinstance(book_ids, list):
        return jsonify({"error": "book_ids must be a list"}), 400
    changed = runtime.library().set_collection_books(
        collection_id, [str(value) for value in book_ids], add=payload.get("add", True) is not False
    )
    return jsonify({"changed": changed, "collections": runtime.library().collections()})

@bp.get("/api/library/search")
def api_library_search():
    """Cross-book search: starts a background scan and reports its progress.

    Parsing 94 EPUBs to look for a phrase cannot happen inside a request, so the
    first call starts a job, later calls (the UI polls) return whatever has been
    found so far plus a ``state`` the page can show.
    """
    query = (request.args.get("q") or "").strip()
    if not query:
        return jsonify({"error": "q is required"}), 400
    if len(query) > 200:
        return jsonify({"error": "q too long (max 200)"}), 400
    _library_ready()
    if runtime.library().search_needed(query):
        runtime.library().search_start(query)
    return jsonify(runtime.library().search_state(query))
