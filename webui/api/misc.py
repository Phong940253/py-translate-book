"""misc API routes."""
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

bp = Blueprint('misc', __name__)
from webui.safepaths import _safe_path
from webui import runtime


@bp.route("/set-lang/<code>")
def set_lang(code):
    if code not in i18n.SUPPORTED:
        abort(400)
    target = request.args.get("next") or "/"
    # Only a path of this app: "//host" and "/\\host" are other sites to a browser.
    if not re.fullmatch(r"/(?![/\\])[^\\\x00-\x20]*", target):
        target = "/"
    resp = redirect(target)
    resp.set_cookie("lang", code, max_age=60 * 60 * 24 * 365)
    return resp

@bp.route("/images/<path:filename>")
def serve_image(filename):
    """One illustration from images/generated (and nothing else)."""
    try:
        path = _safe_path(filename, root=runtime.illustration_dir(), exts=runtime.illustration_exts(),
                          what="image")
    except ValueError:
        abort(404)
    resp = send_file(path)
    if path.lower().endswith(".svg"):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox")
    return resp

@bp.route("/download")
def download():
    """Download a finished translation (an .epub, inside the project)."""
    try:
        path = _safe_path(request.args.get("path", ""), exts=(".epub",),
                          what="path")
    except ValueError:
        abort(400)
    return send_file(path, as_attachment=True)

@bp.route("/health")
def health():
    return {"status": "ok", "jobs": len(runtime.registry().jobs)}

@bp.get("/api/bootstrap")
def api_bootstrap():
    locale = i18n.resolve_locale(request)
    return jsonify({
        "version": "v2",
        "locale": locale,
        "i18n": i18n.table(locale),
        "config_path": runtime.default_config_path(),
        "legacy": {
            "library": "/books",
            "reader": "/read",
            "jobs": "/",
            "keys": "/config/keys",
            "settings": "/config/settings",
            "config": "/config",
            "illustrations": "/illustrations",
        },
    })

@bp.get("/")
def spa_root():
    return _spa_index()

@bp.get("/v2")
@bp.get("/v2/")
@bp.get("/v2/<path:path>")
def legacy_v2(path: str = ""):
    """The app used to live under /v2. Keep old links and the PWA scope alive."""
    query = request.query_string.decode("utf-8")
    target = "/" + path.lstrip("/")
    if target == "/":
        target = "/"
    return redirect(f"{target}{'?' + query if query else ''}", code=302)

@bp.route("/api/<path:path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def api_not_found(path: str):
    """Unknown API path: JSON 404 for every method, never the app shell."""
    return jsonify({"error": f"unknown endpoint: /api/{path}"}), 404

@bp.get("/<path:path>")
def spa_or_asset(path: str):
    """Built assets are files; every other path is a client route.

    Flask matches more specific rules first, so /api/… and /static/… never
    reach this handler."""
    target = os.path.realpath(os.path.join(runtime.dist(), path))
    if target.startswith(os.path.realpath(runtime.dist()) + os.sep) and os.path.isfile(target):
        # The worker and the manifest live next to index.html, not in assets/.
        max_age = 0 if path in ("sw.js",) else None
        return send_from_directory(runtime.dist(), path, max_age=max_age)
    return _spa_index()


_LEGACY_PAGES = {
    "/books": "/library",
    "/config/keys": "/keys",
}


def _spa_index():
    """The app shell. Every client route renders it and React Router decides."""
    path = os.path.join(runtime.dist(), "index.html")
    if not os.path.isfile(path):
        return jsonify({
            "error": "WebUI chưa build.",
            "hint": "cd frontend && npm run build",
        }), 503
    response = send_from_directory(runtime.dist(), "index.html")
    response.headers["Cache-Control"] = "no-cache"
    return response
