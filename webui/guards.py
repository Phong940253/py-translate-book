"""Request guards: LAN-only, same-origin writes, opt-in token, job ids,
and the no-store policy."""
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

import webui.core_runner as core_runner
from translator import paths
import webui.config_schema as config_schema
from webui.jobs import JobRegistry, LOG_TAIL_LINES
from webui.config_store import load_config, mask_config, save_config_text, save_config_dict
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

from translator.job import (
    list_supported_engines,
    list_engine_models,
)
from translator.model_lister import fetch_models



TOKEN_ENV = "PYTB_WEBUI_TOKEN"

TOKEN_COOKIE = "pytb_webui"

_TOKEN_FREE_PATHS = {"/health"}

_TOKEN_FREE_PREFIXES = ("/assets/",)

_UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

def _is_lan(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local

def _lan_only():
    """Never answer the public internet. Internet scanners already knock on
    port 5000 (their TLS handshakes log as 400 "Bad request version").
    LAN/loopback clients pass; set WEBUI_PUBLIC=1 if you front the app with a
    tunnel/VPN of your own — and then set PYTB_WEBUI_TOKEN as well, because a
    proxy makes remote_addr look local."""
    if os.environ.get("WEBUI_PUBLIC") == "1":
        return
    if not _is_lan(request.remote_addr or ""):
        abort(403)

def _same_origin_only():
    """Reject state-changing requests a browser marks as cross-site.

    Every write endpoint takes no credential, so without this any website the
    reader visits can submit a form to http://<lan-ip>:5000/api/tts/cache/clear
    from the reader's own browser. Sec-Fetch-Site is sent by every current
    browser; when it is absent (curl, tests, old browsers) we stay compatible.
    """
    if request.method not in _UNSAFE_METHODS:
        return
    site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site and site not in ("same-origin", "none"):
        abort(403, description="cross-site request refused")
    origin = (request.headers.get("Origin") or "").strip()
    if origin and origin != "null":
        origin_host = urllib.parse.urlsplit(origin).netloc.lower()
        if origin_host and origin_host != (request.headers.get("Host") or "").lower():
            abort(403, description="cross-origin request refused")

def _token_gate():
    """Require PYTB_WEBUI_TOKEN when it is set (off by default).

    Accepts the token as a header (API clients), as ``?token=`` (one-time link
    from a phone) or as the cookie that ``?token=`` leaves behind, so the SPA
    keeps working after the first open without any frontend change.
    """
    expected = os.environ.get(TOKEN_ENV, "").strip()
    if not expected:
        return
    if request.path in _TOKEN_FREE_PATHS:
        return
    if any(request.path.startswith(prefix) for prefix in _TOKEN_FREE_PREFIXES):
        return
    supplied = (
        request.headers.get("X-WebUI-Token")
        or request.args.get("token")
        or request.cookies.get(TOKEN_COOKIE)
        or ""
    ).strip()
    if supplied and hmac.compare_digest(supplied, expected):
        g.token_ok = True
        return
    if request.path.startswith("/api/"):
        return jsonify({"error": "token required", "token_required": True}), 401
    return Response(
        "<!DOCTYPE html><html><body><h1>Token required</h1>"
        "<p>Open this app with <code>?token=...</code> once, then the cookie keeps you in.</p>"
        "</body></html>",
        status=401,
        mimetype="text/html",
    )

def _job_id_gate():
    """A job id becomes a filename, so it must be an id and nothing else.

    Without this ``DELETE /api/jobs/..\\package`` deleted an arbitrary .json
    file: the id was joined straight into ``<job dir>/<id>.json``.
    """
    jid = (request.view_args or {}).get("job_id")
    if jid is not None and not _JOB_ID_RE.fullmatch(str(jid)):
        abort(400, description="invalid job id")

def _token_cookie(resp):
    """Remember a token that arrived in the URL so the SPA works afterwards."""
    if g.get("token_ok") and request.args.get("token"):
        resp.set_cookie(
            TOKEN_COOKIE,
            os.environ.get(TOKEN_ENV, ""),
            max_age=30 * 24 * 3600,
            httponly=True,
            samesite="Lax",
        )
    return resp

def _no_cache(resp):
    """Never let the browser serve HTML pages or JSON API responses from cache.

    Without an explicit policy the browser may heuristic-cache a page and serve
    a stale copy on F5 (soft reload); navigating to another tab then back
    triggers a fresh navigation and re-reads the server, which is exactly the
    "stale on F5" symptom. Static assets are left alone (they may be cached),
    and so is any response that states its own max-age (e.g. the cover route —
    its artwork is refetched on every lock-screen metadata update).
    """
    cc = resp.headers.get("Cache-Control", "")
    if resp.mimetype in ("text/html", "application/json") and "max-age" not in cc:
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Expires"] = "0"
    return resp


def install(app) -> None:
    """Attach every guard to ``app`` (order matters: LAN, origin, token, id)."""
    app.before_request(_lan_only)
    app.before_request(_same_origin_only)
    app.before_request(_token_gate)
    app.before_request(_job_id_gate)
    app.after_request(_no_cache)
    app.after_request(_token_cookie)
