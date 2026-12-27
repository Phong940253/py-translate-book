"""{
    "create_app(): build the Flask app, register the guards and the blueprints."
}

Run:  python -m webui.app   (or: python webui/app.py)
Open: http://127.0.0.1:5000

The routing lives in ``webui/api/*`` (one blueprint per area), shared helpers in
``webui/services.py``, request guards in ``webui/guards.py``, path safety in
``webui/safepaths.py``. This module only wires them together, which is what lets
tests build a client without importing 2 400 lines of routes.
"""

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
import webui.cors as cors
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
from webui.voices import voices_bp
from webui.auth import bp as auth_bp
import webui.reader as reader
import webui.library_db as library_db
import webui.lookup as lookup
import webui.i18n as i18n

from pytb.job import (
    list_supported_engines,
    list_engine_models,
)
from pytb.model_lister import fetch_models

from translator import paths

import webui.guards as guards
import webui.services as services
from webui.api import register_all
from webui.sidecar import SidecarUnreadable
from pytb.registry import JobRegistry

# ---------------------------------------------------------------------------
# Module state, created once per process.
#
# Route modules reach these through ``webui.runtime`` so a test can still patch
# ``webui.app.registry`` / ``webui.app.LIBRARY`` and be believed.
# ---------------------------------------------------------------------------

PROJECT_ROOT = paths.PROJECT_ROOT
DEFAULT_CONFIG_PATH = paths.CONFIG_PATH
# Built single-page app (cd frontend && npm run build).
DIST = paths.DIST
ILLUSTRATION_DIR = paths.ILLUSTRATION_DIR
ILLUSTRATION_EXTS = paths.IMAGE_EXTS
READING_STATS_PATH = paths.READING_STATS_PATH
MUSIC_DIR = paths.MUSIC_DIR

# Rendered read-aloud audio lives on disk (cache/tts/, git-ignored) so chapters
# can be pre-generated and played from disk instead of waiting for the model.
tts.ENGINE.enable_disk(paths.TTS_CACHE_DIR)

# The library is an index, not a scan: cache/library.sqlite3 answers every list
# request and a background pass refreshes only the files that changed.
LIBRARY = library_db.LibraryIndex(
    db_path=paths.LIBRARY_DB_PATH,
    dirs=book_store.DEFAULT_LIBRARY_DIRS,
    tts_db=os.path.join(paths.TTS_CACHE_DIR, "cache.sqlite3"),
)

registry = JobRegistry()

# Compatibility aliases: these were module globals of this file before the split
# and are still patched by tests (and read by a few callers).
TOKEN_ENV = guards.TOKEN_ENV
TOKEN_COOKIE = guards.TOKEN_COOKIE
JOB_STALE_SECS = services.JOB_STALE_SECS


def _install_error_handlers(app: Flask) -> None:
    """JSON answers for failures any route can meet."""

    @app.errorhandler(SidecarUnreadable)
    def _sidecar_unreadable(exc):
        # 503, not an empty list: the browser must not take "locked" for "none".
        return jsonify({"error": str(exc)}), 503

    @app.errorhandler(413)
    def _too_large(exc):
        return jsonify({"error": "file or request is too large"}), 413


def create_app() -> Flask:
    """Build the app (guards first, then blueprints)."""
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024
    cors.install(app)
    guards.install(app)
    _install_error_handlers(app)
    register_all(app)
    app.register_blueprint(music_bp)
    app.register_blueprint(voices_bp)
    app.register_blueprint(auth_bp)
    app.extensions["pytb"] = {"registry": registry, "library": LIBRARY, "services": services}
    return app


app = create_app()


def _env_flag(name: str) -> bool:
    return (os.environ.get(name, "") or "").strip().lower() in ("1", "true", "yes", "on")


def tls_options():
    """``(cert, key)`` when ``WEBUI_TLS=1``, else ``None``.

    A phone only gets the offline PWA on a *secure origin*: ``http://<lan-ip>``
    has no service worker at all, so nothing is cached and "tải về offline" has
    nowhere to put the book. Opt-in, and the default stays plain HTTP — this
    changes what a phone on the LAN can install, not how the app behaves.
    """
    if not _env_flag("WEBUI_TLS"):
        return None
    folder = os.path.join(paths.PROJECT_ROOT, "var", "tls")
    cert = os.environ.get("WEBUI_CERT") or os.path.join(folder, "lan-cert.pem")
    key = os.environ.get("WEBUI_KEY") or os.path.join(folder, "lan-key.pem")
    for path in (cert, key):
        if not os.path.isfile(path):
            raise SystemExit(
                f"WEBUI_TLS=1 but {path} is missing — create it with "
                "python tools/qa/make_lan_cert.py")
    return cert, key


class _ProbeQuietHandler(WSGIRequestHandler):
    """Silence non-HTTP probes in the access log. A TLS handshake (or any
    scanner garbage) reaches the parser as a binary "request line", and
    werkzeug then prints a 400 ``Bad request version`` plus a line of raw
    bytes to the console. Every request log path funnels through log() —
    drop only the ones whose request line does not start with an HTTP
    method; real requests, their errors and the startup banner keep
    printing."""

    _METHODS = ("GET ", "POST ", "PUT ", "HEAD ", "DELETE ",
                "OPTIONS ", "PATCH ", "TRACE ", "CONNECT ")

    def log(self, type, message, *args):
        line = getattr(self, "requestline", "") or ""
        if line and not line.startswith(self._METHODS):
            return
        super().log(type, message, *args)


if __name__ == "__main__":
    # LAN access: bind all interfaces by default so phones/tablets on the same
    # network can open http://<lan-ip>:5000. Set WEBUI_HOST=127.0.0.1 to lock
    # the UI to this machine only.
    host = os.environ.get("WEBUI_HOST", "0.0.0.0")
    # A second instance is useful for checking a change without touching the
    # server you are reading from (WEBUI_PORT=5058).
    port = int(os.environ.get("WEBUI_PORT", "5000"))
    scope = "local only" if host in ("127.0.0.1", "localhost") else "LAN reachable"
    tls = tls_options()
    scheme = "https" if tls else "http"
    hint = ""
    if tls:
        hint = ("\n  phone: open https://<lan-ip>:%d and install the PWA "
                "(needs the CA from var/tls installed once)" % port)
    print(f"Web UI running at {scheme}://127.0.0.1:{port}  ({scope}){hint}")
    app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True,
            ssl_context=tls, request_handler=_ProbeQuietHandler)

