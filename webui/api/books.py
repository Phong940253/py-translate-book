"""books API routes."""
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
import os
import re
import struct
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import zipfile

from ebooklib.epub import EpubException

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
from pytb import tts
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

bp = Blueprint('books', __name__)
from webui.services import _book_image, _validate_epub
from webui import runtime


@bp.get("/api/illustrations")
def api_illustrations():
    images = []
    if os.path.isdir(runtime.illustration_dir()):
        for name in sorted(os.listdir(runtime.illustration_dir())):
            if name.lower().endswith(runtime.illustration_exts()):
                images.append({"name": name, "url": f"/images/{name}"})
    return jsonify({"images": images, "dir": runtime.illustration_dir()})

@bp.get("/api/books/cover")
def api_book_cover():
    """Cover art with a real placeholder for books without a cover.

    The v1 endpoint answers 404 for covers that do not exist, which is fine
    for the server-rendered library but produces a burst of browser console
    errors when a grid of 60 cards mounts.  Returning the placeholder with a
    200 keeps the v2 library quiet while preserving the same caching policy.
    """
    path = request.args.get("path", "")
    try:
        path = _validate_epub(path)
    except ValueError:
        return send_from_directory(runtime.dist(), "cover-placeholder.svg", max_age=3600)
    cover = get_cover(path)
    if not cover:
        return send_from_directory(runtime.dist(), "cover-placeholder.svg", max_age=3600)
    data, mime = cover
    return _book_image(data, mime, 3600)

@bp.get("/api/books/preview")
def api_book_preview():
    path = request.args.get("path", "")
    try:
        path = _validate_epub(path)
        chapter = int(request.args.get("chapter", "1"))
        max_chars = int(request.args.get("max_chars", "4000"))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        text, total = book_store.preview_chapter(path, chapter, max_chars)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except (zipfile.BadZipFile, EpubException, SyntaxError, KeyError, OSError) as exc:
        # SyntaxError: lxml's XMLSyntaxError for a broken OPF.
        return jsonify({"error": f"cannot read this EPUB: {exc}"}), 422
    return jsonify({
        "path": path,
        "chapter": chapter,
        "total": total,
        "shown": len(text),
        "text": text,
    })

@bp.get("/api/reader/chapter")
def api_reader_chapter():
    """Chapter items for v2 TTS/search clients (same backend as v1)."""
    path = request.args.get("path", "")
    try:
        path = _validate_epub(path)
        n = int(request.args.get("n", "1"))
        doc = reader.load_book(path)
        chapter = doc.chapter(n)
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"{type(exc).__name__}: {exc}"}), 422
    tts.ENGINE.note_chapter(doc.path, n)
    return jsonify(chapter)
