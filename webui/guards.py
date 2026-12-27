"""Request guards: who you are, same-origin writes, opt-in token, job ids,
and the no-store policy.

Identity has three shapes (see docs/login-plan.md):

* a request from the LAN is the owner — one person, many devices, no password;
* a request from outside with a valid session cookie is that account;
* anything else is a reader: it may look and listen. With a session it also
  keeps its own reading position, notes and statistics (separate from the
  owner's, see ``services.sidecar_base``); it may never change the app.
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
from translator import paths
import webui.config_schema as config_schema
from webui.cors import APP_ORIGINS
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
from pytb import users as user_store
from webui import rate_limit

from pytb.job import (
    list_supported_engines,
    list_engine_models,
)
from pytb.model_lister import fetch_models



TOKEN_ENV = "PYTB_WEBUI_TOKEN"

TOKEN_COOKIE = "pytb_webui"

AUTH_COOKIE = "pytb_session"

_TOKEN_FREE_PATHS = {"/health"}

_TOKEN_FREE_PREFIXES = ("/assets/",)

#: Writes a signed-in reader is allowed to make: their own place in the book,
#: their own notes, and their own statistics. Everything else that changes the
#: app is the owner's. Anonymous visitors have no "own", so they get a 401 and
#: the browser keeps their place locally.
READER_WRITES = (
    "/api/reader/state",
    "/api/reader/annotations",
    "/api/reading/sync",
)

#: Reading aloud is a POST only because the text goes in the body; it changes
#: nothing. Exact paths: ``/api/tts/cache/...`` below them does.
_LISTEN_PATHS = {"/api/tts", "/api/tts/stream"}

#: Answered before anyone is identified (otherwise the login page cannot render,
#: because the shell, its assets and the manifest all come from here).
_AUTH_FREE_PATHS = {"/health", "/sw.js", "/manifest.webmanifest", "/favicon.svg"}
_AUTH_FREE_PREFIXES = ("/assets/", "/icon-", "/api/auth/")

#: Owner-only for *every* method: these are the app's controls, not its content.
#: A reader may read the library, not the job queue or the API keys.
_OWNER_ONLY_PREFIXES = ("/api/admin/", "/api/config", "/api/jobs", "/api/crawl", "/api/keys")

_UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

#: The home network. Written out instead of ``ipaddress.is_private``, which also
#: answers True for reserved and documentation ranges (203.0.113.0/24 is
#: "private" there) — using it made a public test address an admin.
_LAN_NETWORKS = tuple(
    ipaddress.ip_network(net)
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


def _is_lan(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    for extra in (os.environ.get("PYTB_LAN_RANGES") or "").split(","):
        extra = extra.strip()
        if not extra:
            continue
        try:
            if ip in ipaddress.ip_network(extra):
                return True
        except ValueError:
            continue
    if ip.is_loopback or ip.is_link_local:
        return True
    return any(ip in network for network in _LAN_NETWORKS if network.version == ip.version)

def _lan_only():
    """Who may talk to this server at all.

    Internet scanners knock on port 5000 already (their TLS handshakes log as 400
    "Bad request version"), so the public internet is refused until the owner
    says otherwise. Having accounts is *not* permission: the config file holds
    provider API keys, so a server that one day gains a user must not silently
    become reachable from the internet. Two explicit opt-ins: WEBUI_PUBLIC=1
    (the existing tunnel/VPN switch) or PYTB_ALLOW_REMOTE=1 ("let people sign in
    from outside"). Once open, an anonymous outsider is only a reader — never an
    owner.
    """
    if os.environ.get("WEBUI_PUBLIC") == "1":
        return
    if os.environ.get("PYTB_ALLOW_REMOTE") == "1":
        return
    if _is_lan(request.remote_addr or ""):
        return
    abort(403)


def _identity():
    """Decide ``g.lan`` / ``g.user`` / ``g.role`` for the rest of the request.

    LAN is decided by ``remote_addr`` and nothing else. ``X-Forwarded-For`` is
    attacker-controlled, and trusting it would turn "I am on 192.168.1.5" into an
    admin login on a public server; set PYTB_TRUST_PROXY=1 only behind a proxy
    that overwrites the header.
    """
    addr = request.remote_addr or ""
    trusted_proxy = os.environ.get("PYTB_TRUST_PROXY") == "1"
    forwarded = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    if trusted_proxy and forwarded:
        addr = forwarded
    #: Whom to rate-limit: behind a trusted proxy every visitor shares its address.
    g.client_addr = addr or "?"
    g.lan = _is_lan(addr)
    g.user = None
    g.role = user_store.READER
    if g.lan:
        g.role = user_store.OWNER
        return
    token = request.cookies.get(AUTH_COOKIE) or ""
    user = user_store.session_user(token) if token else None
    if user:
        g.user = user
        g.role = user.get("role") or user_store.READER


def _role_gate():
    """Readers read. Anything that changes the app is the owner's.

    A write from outside the LAN without a session answers 401 (the SPA opens the
    login page); a write from a *known* reader answers 403 (they are someone, just
    not someone who may do this).
    """
    if request.path in _AUTH_FREE_PATHS:
        return
    if any(request.path.startswith(prefix) for prefix in _AUTH_FREE_PREFIXES):
        return
    if g.get("role") == user_store.OWNER:
        return
    if any(request.path.startswith(prefix) for prefix in _OWNER_ONLY_PREFIXES):
        if not g.get("user") and request.path.startswith("/api/"):
            return jsonify({"error": "cần đăng nhập", "login_required": True}), 401
        return jsonify({"error": "cần quyền quản trị", "role": g.get("role")}), 403
    if request.method not in _UNSAFE_METHODS:
        return
    if request.path in _LISTEN_PATHS:
        return
    if g.get("user") and any(
            request.path == path or request.path.startswith(path + "/")
            for path in READER_WRITES):
        return
    if not g.get("user") and request.path.startswith("/api/"):
        return jsonify({"error": "cần đăng nhập", "login_required": True}), 401
    return jsonify({"error": "cần quyền quản trị", "role": g.get("role")}), 403

def _rate_gate():
    """Slow down writes and speech from outside the LAN (429 + Retry-After).

    The home network is left alone: it is the owner, and one person reading
    aloud while a book is edited must never be throttled.
    """
    if g.get("lan") or request.method not in _UNSAFE_METHODS:
        return
    if request.path.startswith("/api/auth/"):  # login has its own, tighter rule
        return
    rule = "tts" if request.path in _LISTEN_PATHS else "write"
    allowed, retry = rate_limit.hit(rule, g.client_addr)
    if allowed:
        return
    response = jsonify({"error": f"quá nhiều yêu cầu. Thử lại sau {retry} giây.",
                        "retry_after": retry})
    response.status_code = 429
    response.headers["Retry-After"] = str(retry)
    return response


def _json_object_only():
    """Every JSON body of this API is an object; routes call ``.get`` on it.

    A list or a string used to reach that call and answer an HTML 500.
    """
    if request.method not in _UNSAFE_METHODS or not request.is_json:
        return
    body = request.get_json(silent=True)
    if body is not None and not isinstance(body, dict):
        return jsonify({"error": "the JSON body must be an object"}), 400


def _same_origin_only():
    """Reject state-changing requests a browser marks as cross-site.

    Every write endpoint takes no credential, so without this any website the
    reader visits can submit a form to http://<lan-ip>:5000/api/tts/cache/clear
    from the reader's own browser. Sec-Fetch-Site is sent by every current
    browser; when it is absent (curl, tests, old browsers) we stay compatible.

    The Android app is the exception and must be: it serves its own bundle from
    ``https://localhost`` and talks to Flask on the LAN address, so the browser
    labels every one of its writes ``cross-site``. Only the origins in
    ``cors.APP_ORIGINS`` get that pass — the same short list CORS already
    answers, which no website on the internet can forge. Without it the app
    could read a book and never play it: ``POST /api/tts/stream`` (read aloud)
    and the music controls answered 403 while every GET looked healthy.
    """
    if request.method not in _UNSAFE_METHODS:
        return
    origin = (request.headers.get("Origin") or "").strip()
    from_shell = origin in APP_ORIGINS
    site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site and site not in ("same-origin", "none") and not from_shell:
        abort(403, description="cross-site request refused")
    if origin and origin != "null" and not from_shell:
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
    if supplied and hmac.compare_digest(
            supplied.encode("utf-8", "replace"), expected.encode("utf-8", "replace")):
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
    """Attach every guard to ``app`` (order matters: LAN, identity, origin,
    role, token, rate, id, body)."""
    app.before_request(_lan_only)
    app.before_request(_identity)
    app.before_request(_role_gate)
    app.before_request(_same_origin_only)
    app.before_request(_token_gate)
    app.before_request(_rate_gate)
    app.before_request(_job_id_gate)
    app.before_request(_json_object_only)
    app.after_request(_no_cache)
    app.after_request(_token_cookie)
