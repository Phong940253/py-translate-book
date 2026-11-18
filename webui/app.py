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

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.yaml")
# Built single-page app (cd frontend && npm run build).
DIST = os.path.join(PROJECT_ROOT, "webui", "static", "app")
ILLUSTRATION_DIR = os.path.join(PROJECT_ROOT, "images", "generated")
ILLUSTRATION_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".svg")

# Rendered read-aloud audio lives on disk (cache/tts/, git-ignored) so
# chapters can be pre-generated from the read-aloud panel and playback
# streams off disk instead of waiting for the model; a chapter costs one
# MP3 + one index file. See reader.TTSChapterCache.
reader.ENGINE.enable_disk(os.path.join(PROJECT_ROOT, "cache", "tts"))

# The library is an index, not a scan: cache/library.sqlite3 answers every list
# request, and a background pass refreshes only the files whose (mtime, size)
# changed. See webui/library_db.py for why this replaced the 33 s rebuild.
LIBRARY = library_db.LibraryIndex(
    db_path=os.path.join(PROJECT_ROOT, "cache", "library.sqlite3"),
    dirs=book_store.DEFAULT_LIBRARY_DIRS,
    tts_db=os.path.join(PROJECT_ROOT, "cache", "tts", "cache.sqlite3"),
)

# Sections users cannot overwrite with the "add provider" form (built-in
# engines + non-engine config groups).
RESERVED_CONFIG_SECTIONS = {
    "openai", "gemini", "webai",
    "translation", "illustration", "consistency", "discord",
}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024


def _is_lan(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


# The UI can rewrite provider keys (config.yaml), run jobs and delete files, so
# three independent guards sit in front of every request:
#
#   _lan_only        - never answer the public internet (see below).
#   _same_origin_only- refuse state-changing requests sent by another site
#                      (any page the reader visits could otherwise form-POST
#                      /api/tts/cache/clear and wipe the rendered audio).
#   _token_gate      - opt-in password: set PYTB_WEBUI_TOKEN to require it.
#                      A tunnel or reverse proxy makes remote_addr look local
#                      (127.0.0.1 / a Docker bridge), which is exactly the case
#                      the LAN check cannot cover; the token can.


@app.before_request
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
registry = JobRegistry()

app.register_blueprint(music_bp)


# ---------------------------------------------------------------------------
# Request guards (see the comment above _lan_only)
# ---------------------------------------------------------------------------

TOKEN_ENV = "PYTB_WEBUI_TOKEN"
TOKEN_COOKIE = "pytb_webui"
# Only these paths answer without a token: the health probe and the built
# assets the shell needs before the token cookie exists.
_TOKEN_FREE_PATHS = {"/health"}
_TOKEN_FREE_PREFIXES = ("/assets/",)
_UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


@app.before_request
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


@app.before_request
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


@app.before_request
def _job_id_gate():
    """A job id becomes a filename, so it must be an id and nothing else.

    Without this ``DELETE /api/jobs/..\\package`` deleted an arbitrary .json
    file: the id was joined straight into ``<job dir>/<id>.json``.
    """
    jid = (request.view_args or {}).get("job_id")
    if jid is not None and not _JOB_ID_RE.fullmatch(str(jid)):
        abort(400, description="invalid job id")


@app.after_request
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


def _live_job(job_id: str):
    """Return the job with a status the UI and the user can trust.

    A subprocess worker writes the job JSON itself, so this process's cached
    Job can still say "running" after the worker died -- which used to make
    Resume answer 409 "cannot resume a running job" for a job the UI already
    showed as errored, and made Delete refuse a dead job.  When no worker of
    this process owns the job, the persisted JSON wins.
    """
    job = registry.get(job_id)
    if job is None:
        return None
    if not core_runner.job_is_alive(job_id):
        registry.reload(job_id)
    return job


# A worker rewrites its record and log continuously (progress events, log
# lines, the pre-render engine report). A "running" job that has been silent
# this long, with no process behind it, is a dead record.
JOB_STALE_SECS = float(os.environ.get("PYTB_JOB_STALE", "180"))


def _pid_alive(pid) -> bool:
    """True when a process with this PID still exists (any process, not just
    one this server started)."""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        # SYNCHRONIZE lets us wait; QUERY_LIMITED_INFORMATION is enough to open.
        handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)
        if not handle:
            return False
        try:
            # WAIT_TIMEOUT (0x102) = still running.
            return kernel32.WaitForSingleObject(handle, 0) == 0x102
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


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
    if core_runner.job_is_alive(job.id):
        return False
    if _pid_alive(getattr(job, "worker_pid", None)):
        return False
    if time.time() - registry.last_activity(job.id) < JOB_STALE_SECS:
        return False
    job.status = "interrupted"
    registry.save(job)
    return True


@app.after_request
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


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def _job_roots() -> list:
    """Folders a job may read from and write to.

    The project (books, output) and the OS temp folder (tests, throwaway runs)
    plus anything in PYTB_JOB_ROOTS. Nothing else: ``output`` used to be an
    arbitrary write target.
    """
    roots = [PROJECT_ROOT, tempfile.gettempdir()]
    roots.extend(book_store.DEFAULT_LIBRARY_DIRS)
    extra = os.environ.get("PYTB_JOB_ROOTS", "")
    roots.extend(part for part in extra.split(os.pathsep) if part.strip())
    return [os.path.realpath(root) for root in roots if root]


def _inside(root: str, target: str) -> bool:
    """True when ``target`` resolves inside ``root`` (symlinks and ".." included)."""
    root = os.path.realpath(root)
    try:
        return os.path.commonpath([root, os.path.realpath(target)]) == root
    except ValueError:  # different drive letters on Windows
        return False


def _safe_path(value, *, root: str = PROJECT_ROOT, exts=(), must_exist: bool = True,
               what: str = "path") -> str:
    """Resolve a client path and prove it stays inside ``root``.

    A string prefix test cannot do this. ``/images`` and ``/download`` used to
    compare ``startswith`` on a path that still contained "..", so a backslash
    plus two dots read any file on the disk — including config.yaml with the
    provider keys. realpath collapses the dots (and symlinks) and commonpath
    then proves containment.
    """
    raw = str(value or "").strip()
    if not raw:
        raise ValueError(f"{what} is required")
    target = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(root, raw))
    if not _inside(root, target):
        raise ValueError(f"{what} is outside the folder this endpoint serves")
    if must_exist and not os.path.isfile(target):
        raise ValueError(f"{what} does not exist")
    if exts and not target.lower().endswith(tuple(exts)):
        raise ValueError(f"{what} must be one of: {', '.join(exts)}")
    return target


def _job_paths_error(params: dict) -> str | None:
    """Validate every path a job carries before the worker sees it.

    ``input``/``output``/``config_path``/``global_rules_path`` were never
    checked, which made ``output`` an arbitrary file-write target once a
    chapter finished.
    """
    roots = _job_roots()

    def allowed(path: str) -> bool:
        return any(_inside(root, path) for root in roots)

    inp = str(params.get("input") or "").strip()
    if not inp:
        return "input is required"
    if not inp.lower().endswith(".epub"):
        return "input must be an .epub"
    if not os.path.isfile(inp):
        return "input does not exist"
    if not allowed(inp):
        return "input is outside the folders this app may translate"

    out = str(params.get("output") or "").strip()
    if not out:
        return "output is required"
    if not out.lower().endswith(".epub"):
        return "output must be an .epub"
    if not allowed(os.path.dirname(out) or "."):
        return "output is outside the folders this app may write"

    cfg = str(params.get("config_path") or "").strip()
    if cfg and (
        not os.path.isfile(cfg)
        or not allowed(cfg)
        or not cfg.lower().endswith((".yaml", ".yml"))
    ):
        return "config_path must be a .yaml file inside the allowed folders"

    rules = str(params.get("global_rules_path") or "").strip()
    if rules and (
        not allowed(rules) or not rules.lower().endswith(".json")
    ):
        return "global_rules_path must be a .json file inside the allowed folders"
    return None


# ---------------------------------------------------------------------------
# Outbound endpoints (provider base_url, Discord webhook)
# ---------------------------------------------------------------------------

_ALLOW_PRIVATE_ENDPOINTS_ENV = "PYTB_ALLOW_PRIVATE_ENDPOINTS"
_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localdomain", ".localhost")
_METADATA_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}


def _endpoint_key(url: str) -> str:
    """``host:port`` for comparing endpoints (scheme ignored)."""
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    host = (parsed.hostname or "").lower()
    if not host:
        return ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return f"{host}:{port}"


def _existing_endpoints(cfg: dict) -> set:
    keys = set()
    for value in (cfg or {}).values():
        if isinstance(value, dict):
            for field in ("base_url", "webhook_url"):
                key = _endpoint_key(value.get(field)) if value.get(field) else ""
                if key:
                    keys.add(key)
    return keys


def _endpoint_problem(url: str, existing: set) -> str | None:
    """Reject endpoints that let the server be pointed at itself or the cloud.

    A provider ``base_url`` is fetched by this process, so accepting an
    arbitrary one is an SSRF primitive (169.254.169.254 answered when tried).
    Link-local/metadata hosts are always refused; loopback and RFC1918 hosts
    stay usable only when they are already configured — that is how Ollama and
    the webai proxy work — so an attacker cannot add a new internal target.
    Set PYTB_ALLOW_PRIVATE_ENDPOINTS=1 to add one deliberately from the UI.
    """
    raw = str(url or "").strip()
    if not raw:
        return None
    parsed = urllib.parse.urlsplit(raw if "://" in raw else "http://" + raw)
    if parsed.scheme not in ("http", "https"):
        return "only http(s) endpoints are supported"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return "endpoint has no host"
    if host in _METADATA_HOSTS or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return f"{host} is a cloud-metadata or local-only host and is refused"

    address = None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if address.is_link_local or address.is_multicast or address.is_unspecified:
            return f"{host} is a link-local/unspecified address and is refused"
        private = address.is_loopback or address.is_private
    else:
        private = host == "localhost"
    if private:
        if os.environ.get(_ALLOW_PRIVATE_ENDPOINTS_ENV) == "1":
            return None
        if _endpoint_key(raw) in existing:
            return None
        return (
            f"{host} is a loopback/private address; configure it in config.yaml "
            f"(or set {_ALLOW_PRIVATE_ENDPOINTS_ENV}=1)"
        )
    return None


def _guard_endpoints(old_cfg: dict, new_cfg: dict) -> str | None:
    """Validate every endpoint the save would introduce."""
    existing = _existing_endpoints(old_cfg)
    for section, value in (new_cfg or {}).items():
        if not isinstance(value, dict):
            continue
        for field in ("base_url", "webhook_url"):
            url = str(value.get(field) or "").strip()
            if not url:
                continue
            problem = _endpoint_problem(url, existing)
            if problem:
                return f"{section}.{field}: {problem}"
    return None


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


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------


@app.route("/api/jobs/<job_id>/rules")
def api_job_rules(job_id):
    """Return the global cross-chapter rules for a job (JSON)."""
    job = registry.get(job_id)
    if not job:
        abort(404)
    # Determine rules path from job params (same logic as run_translation)
    output = (job.params or {}).get("output", "")
    if not output:
        return jsonify({"error": "no output path"}), 404
    rules_path = os.path.splitext(output)[0] + ".rules.json"
    if not os.path.exists(rules_path):
        return jsonify({
            "characters": {},
            "narration_defaults": {},
            "fallback": "",
            "meta": {
                "chapter": None,
                "total_characters": 0,
                "returned_characters": 0,
                "has_analysis": False,
            },
        })
    chapter_arg = request.args.get("chapter")
    chapter: int | None = None
    if chapter_arg not in (None, ""):
        try:
            chapter = int(chapter_arg)
        except (TypeError, ValueError):
            return jsonify({"error": "bad chapter"}), 400

    try:
        from translator.global_rules import GlobalRulesManager
        mgr = GlobalRulesManager(rules_path)
        mgr.load()
        state = mgr.state
        only = None
        analysis = None
        if chapter is not None:
            # Scope to the characters this chapter's own analysis named — a
            # long book accumulates thousands of rules and 1MB of analyses.
            analysis = mgr.get_raw_analysis(chapter)
            only = (
                mgr.chars_in_analysis(analysis, known=set(state.characters))
                if analysis
                else set()
            )
        chars = {
            name: {
                "names": entry.names,
                "calls": entry.calls,
                "pronouns": entry.pronouns,
                # quan hệ (bố con, vợ chồng, bạn thân, người yêu, …) live in
                # the entry itself; a returned character shows its full
                # relationship profile even when the other endpoint belongs
                # to another chapter.
                "relations": entry.relations,
                "notes": entry.notes,
            }
            for name, entry in state.characters.items()
            if only is None or name in only
        }
        return jsonify({
            "characters": chars,
            "narration_defaults": state.narration_defaults,
            "fallback": state.fallback,
            "analyses": (
                ({str(chapter): analysis} if analysis else {})
                if chapter is not None
                else mgr.get_all_analyses()
            ),
            "meta": {
                "chapter": chapter,
                "total_characters": len(state.characters),
                "returned_characters": len(chars),
                "has_analysis": analysis is not None,
            },
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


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
    if not LIBRARY.status()["scanned_at"]:
        LIBRARY.refresh_async()
    else:
        LIBRARY.maybe_refresh()
    return LIBRARY.empty()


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


@app.route("/api/library")
def api_library():
    """Legacy list: every card, from the index (kept for older clients)."""
    if request.args.get("refresh") == "1":
        LIBRARY.refresh_async()
    _library_ready()
    cards = sorted(
        LIBRARY.groups(),
        key=lambda card: (library_db._RANK_ORDER.get(card["rank"], 9),
                          (card["title"] or "").casefold()),
    )
    return jsonify(_slim_library({
        "groups": [_library_card_group(card) for card in cards],
        "stats": LIBRARY.stats(),
    }))


@app.get("/api/library/items")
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
    result = LIBRARY.query(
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


@app.post("/api/library/scan")
def api_library_scan():
    """Start a background rescan; returns immediately (the page stays usable)."""
    return jsonify(LIBRARY.refresh_async())


@app.get("/api/library/status")
def api_library_status():
    status = LIBRARY.status()
    status["stats"] = LIBRARY.stats()
    return jsonify(status)


@app.get("/api/library/continue")
def api_library_continue():
    """Cards with a reader position, most recently read first."""
    _library_ready()
    try:
        limit = int(request.args.get("limit") or 6)
    except (TypeError, ValueError):
        limit = 6
    return jsonify({"items": LIBRARY.continue_reading(limit)})


READING_STATS_PATH = os.path.join(PROJECT_ROOT, "cache", "reading_stats.json")
_READING_LOCK = threading.Lock()


def _read_reading_stats() -> dict:
    try:
        with open(READING_STATS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {"devices": {}}
    if not isinstance(data, dict) or not isinstance(data.get("devices"), dict):
        return {"devices": {}}
    return data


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
            value = float(seconds or 0)
            if value > 0:
                days[str(key)] = round(days.get(str(key), 0.0) + value, 1)
        for path, info in (device.get("books") or {}).items():
            if not isinstance(info, dict):
                continue
            seconds = float(info.get("seconds") or 0)
            if seconds <= 0:
                continue
            row = books.setdefault(str(path), {
                "title": str(info.get("title") or path),
                "seconds": 0.0,
                "chapters": 0,
                "lastReadAt": 0,
            })
            row["seconds"] = round(row["seconds"] + seconds, 1)
            row["chapters"] = int(row["chapters"]) + int(info.get("chapters") or 0)
            row["lastReadAt"] = max(int(row["lastReadAt"]), int(info.get("lastReadAt") or 0))
            if info.get("title"):
                row["title"] = str(info["title"])
    return {"days": days, "books": books, "devices": len(devices)}


@app.get("/api/reading/stats")
def api_reading_stats():
    """Reading time merged from every device that synced (localStorage is per browser)."""
    with _READING_LOCK:
        data = _read_reading_stats()
    merged = _merge_reading_devices(data.get("devices") or {})
    merged["updated"] = data.get("updated") or 0
    return jsonify(merged)


@app.post("/api/reading/sync")
def api_reading_sync():
    """Replace this device's totals, then answer with the merged ones."""
    payload = request.get_json(silent=True) or {}
    device = str(payload.get("device") or "").strip()[:64]
    if not device:
        return jsonify({"error": "device required"}), 400
    days = payload.get("days") if isinstance(payload.get("days"), dict) else {}
    books = payload.get("books") if isinstance(payload.get("books"), dict) else {}
    clean_days = {}
    for key, seconds in list(days.items())[:400]:
        try:
            value = float(seconds)
        except (TypeError, ValueError):
            continue
        if value > 0:
            clean_days[str(key)[:10]] = round(value, 1)
    clean_books = {}
    for path, info in list(books.items())[:400]:
        if not isinstance(info, dict):
            continue
        try:
            seconds = float(info.get("seconds") or 0)
        except (TypeError, ValueError):
            continue
        if seconds <= 0:
            continue
        clean_books[str(path)] = {
            "title": str(info.get("title") or path)[:300],
            "seconds": round(seconds, 1),
            "chapters": int(info.get("chapters") or 0),
            "lastReadAt": int(info.get("lastReadAt") or 0),
        }

    with _READING_LOCK:
        data = _read_reading_stats()
        devices = data.get("devices") or {}
        devices[device] = {"days": clean_days, "books": clean_books, "updated": time.time()}
        data = {"devices": devices, "updated": int(time.time())}
        os.makedirs(os.path.dirname(READING_STATS_PATH), exist_ok=True)
        tmp = READING_STATS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        os.replace(tmp, READING_STATS_PATH)
    merged = _merge_reading_devices(devices)
    merged["updated"] = data["updated"]
    return jsonify(merged)


@app.get("/api/library/books/<book_id>")
def api_library_book(book_id: str):
    _library_ready()
    detail = LIBRARY.detail(book_id)
    if detail is None:
        return jsonify({"error": "book not found"}), 404
    if not detail["chapters"]:
        LIBRARY.ensure_chapters(book_id)
        detail = LIBRARY.detail(book_id) or detail
    return jsonify(detail)


@app.get("/api/library/collections")
def api_library_collections():
    return jsonify({"collections": LIBRARY.collections()})


@app.post("/api/library/collections")
def api_library_collection_create():
    payload = request.get_json(silent=True) or {}
    try:
        created = LIBRARY.create_collection(str(payload.get("name") or ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"collection": created, "collections": LIBRARY.collections()}), 201


@app.delete("/api/library/collections/<int:collection_id>")
def api_library_collection_delete(collection_id: int):
    LIBRARY.delete_collection(collection_id)
    return jsonify({"collections": LIBRARY.collections()})


@app.post("/api/library/collections/<int:collection_id>/books")
def api_library_collection_books(collection_id: int):
    payload = request.get_json(silent=True) or {}
    book_ids = payload.get("book_ids") or []
    if not isinstance(book_ids, list):
        return jsonify({"error": "book_ids must be a list"}), 400
    changed = LIBRARY.set_collection_books(
        collection_id, [str(value) for value in book_ids], add=payload.get("add", True) is not False
    )
    return jsonify({"changed": changed, "collections": LIBRARY.collections()})


@app.get("/api/library/search")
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
    state = LIBRARY.search_state(query)
    if state["state"] in ("unknown", "error"):
        LIBRARY.search_start(query)
        state = LIBRARY.search_state(query)
    return jsonify(state)


@app.route("/set-lang/<code>")
def set_lang(code):
    if code not in i18n.SUPPORTED:
        abort(400)
    resp = redirect(request.args.get("next") or "/")
    resp.set_cookie("lang", code, max_age=60 * 60 * 24 * 365)
    return resp


def _validate_epub_path(path: str) -> str:
    """Absolute EPUB path inside the project root (400 on anything else)."""
    # Browsers rewrite "\\" in a URL, so a path can arrive with forward
    # slashes: normalise before the prefix check.
    path = os.path.normpath(path) if path else ""
    if not path or not path.startswith(PROJECT_ROOT) or not os.path.isfile(path):
        abort(400, description="invalid path")
    if not path.lower().endswith(".epub"):
        abort(400, description="not an epub")
    return path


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
    # Browsers rewrite "\\" in a URL, so a path can arrive with forward
    # slashes: normalise before the prefix check.
    path = os.path.normpath(path) if path else ""
    if not path or not path.startswith(PROJECT_ROOT) or not os.path.isfile(path):
        return None, (jsonify({"error": "invalid path"}), 400)
    try:
        return reader.load_book(path), None
    except ValueError as e:
        return None, (jsonify({"error": str(e)}), 400)
    except Exception as e:  # noqa: BLE001 — broken EPUB → clean JSON error
        return None, (jsonify({"error": f"{type(e).__name__}: {e}"}), 422)


@app.route("/api/reader/meta")
def api_reader_meta():
    doc, err = _reader_doc()
    if err:
        return err
    return jsonify(doc.meta())


@app.route("/api/reader/image")
def api_reader_image():
    doc, err = _reader_doc()
    if err:
        return err
    src = request.args.get("src", "")
    data, mime = reader.read_image(doc.path, src)
    if not data:
        abort(404)
    return send_file(io.BytesIO(data), mimetype=mime, max_age=86400)


def _doc_error_page(message: str, status: int):
    """HTML error body — /api/reader/doc is loaded inside the reader iframe."""
    from markupsafe import escape

    return Response(
        f"<!DOCTYPE html><html><body><p>{escape(message)}</p></body></html>",
        status=status,
        mimetype="text/html",
        headers={"Content-Security-Policy": reader.CHAPTER_CSP},
    )


@app.route("/api/reader/toc")
def api_reader_toc():
    """Nested TOC (EPUB3 nav / EPUB2 ncx) + landmarks + page-list."""
    doc, err = _reader_doc()
    if err:
        return err
    return jsonify(doc.toc_payload())


@app.route("/api/reader/doc")
def api_reader_doc():
    """Sanitized chapter document for the reader's sandboxed iframe."""
    doc, err = _reader_doc()
    if err:
        resp, code = err
        data = resp.get_json() or {}
        return _doc_error_page(data.get("error", "error"), code)
    try:
        n = int(request.args.get("n", "1"))
    except (TypeError, ValueError):
        return _doc_error_page("n must be an integer", 400)
    try:
        page = doc.doc_html(n)
    except ValueError as e:
        return _doc_error_page(str(e), 400)
    except Exception as e:  # noqa: BLE001 — broken chapter → readable page
        return _doc_error_page(f"{type(e).__name__}: {e}", 422)
    reader.ENGINE.note_chapter(doc.path, n)   # same write-through context
    return Response(
        page,
        mimetype="text/html",
        headers={
            "Content-Security-Policy": reader.CHAPTER_CSP,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@app.route("/api/reader/res")
def api_reader_res():
    """CSS / image / font straight out of the EPUB zip (chapters are refused)."""
    path = _reader_path()
    ref = request.args.get("ref", "")
    try:
        data, mime = reader.read_resource(path, ref)
    except ValueError:
        data, mime = None, None
    if not data:
        abort(404)
    headers = {"X-Content-Type-Options": "nosniff"}
    if mime == "image/svg+xml":
        # SVG opened as a document could run scripts; force a no-op CSP.
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
    resp = send_file(io.BytesIO(data), mimetype=mime, max_age=86400)
    resp.headers.update(headers)
    return resp


@app.route("/api/reader/state", methods=["GET", "PUT"])
def api_reader_state():
    """Per-book reading state (position + settings) sidecar <book>.reader.json."""
    if request.method == "GET":
        path = _reader_path()
        state = reader.load_state(path)
        # `rev` rides on top of the state (not inside a wrapper) so a cached
        # older client still finds `pos`/`settings` where it expects them.
        state["rev"] = reader.state_rev(path)
        return jsonify(state)
    payload = request.get_json(silent=True) or {}
    state = payload.get("state")
    if not isinstance(state, dict):
        return jsonify({"error": "state object is required"}), 400
    path = _validate_epub_path(str(payload.get("path", "")))
    try:
        rev = reader.update_state(path, state)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except OSError as e:
        return jsonify({"error": f"cannot write state: {e}"}), 500
    return jsonify({"ok": True, "rev": rev})


@app.route("/api/reader/search")
def api_reader_search():
    """Full-book text search (plain scan over the spine, cached per book)."""
    doc, err = _reader_doc()
    if err:
        return err
    q = request.args.get("q", "")
    try:
        max_hits = int(request.args.get("max", "200"))
    except (TypeError, ValueError):
        return jsonify({"error": "max must be an integer"}), 400
    try:
        return jsonify(reader.search_book(doc, q, max_hits=max_hits))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/reader/annotations", methods=["GET", "POST", "PUT", "DELETE"])
def api_reader_annotations():
    """Highlights/notes CRUD on the sidecar ``<book>.ann.json``."""
    if request.method == "GET":
        path = _reader_path()
        return jsonify({"anns": reader.load_anns(path)})

    if request.method == "DELETE":
        path = _validate_epub_path(request.args.get("path", ""))
        ann_id = request.args.get("id", "")
        with reader._ANN_LOCK:
            anns = reader.load_anns(path)
            kept = [a for a in anns if a.get("id") != ann_id]
            if len(kept) == len(anns):
                return jsonify({"error": "unknown id"}), 404
            try:
                reader.save_anns(path, kept)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
            except OSError as e:
                return jsonify({"error": f"cannot write annotations: {e}"}), 500
        return jsonify({"ok": True})

    payload = request.get_json(silent=True) or {}
    path = _validate_epub_path(str(payload.get("path", "")))
    doc, err = _reader_doc_for(path)
    if err:
        return err
    try:
        ann = reader.ann_validate(payload.get("ann"), total=len(doc.chapters))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    now = int(time.time())
    with reader._ANN_LOCK:
        anns = reader.load_anns(path)
        if request.method == "POST":
            ann["id"] = uuid.uuid4().hex[:12]
            ann["created"] = ann["updated"] = now
            anns.append(ann)
            status = 201
        else:  # PUT — replace by id, keep the original creation time
            idx = next(
                (i for i, a in enumerate(anns) if a.get("id") == ann.get("id")), -1
            )
            if idx < 0:
                return jsonify({"error": "unknown id"}), 404
            ann["created"] = anns[idx].get("created", now)
            ann["updated"] = now
            anns[idx] = ann
            status = 200
        try:
            reader.save_anns(path, anns)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except OSError as e:
            return jsonify({"error": f"cannot write annotations: {e}"}), 500
    return jsonify(ann), status


# --------------------------------------------------------------------------
# PWA: manifest + service worker (scope must be the site root)
# --------------------------------------------------------------------------


@app.route("/api/reader/lookup", methods=["POST"])
def api_reader_lookup():
    payload = request.get_json(silent=True) or {}
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "text is required"}), 400
    ctx = payload.get("ctx")
    try:
        return jsonify(lookup.explain(
            load_config(),
            text.strip()[: lookup.MAX_TEXT],
            ctx.strip()[: lookup.MAX_CTX] if isinstance(ctx, str) else "",
        ))
    except lookup.LookupError as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/tts/voices")
def api_tts_voices():
    reader.ENGINE.ensure_warm()
    return jsonify(reader.ENGINE.status())


@app.route("/api/tts", methods=["POST"])
def api_tts():
    payload = request.get_json(silent=True) or {}
    text = payload.get("text")
    voice = payload.get("voice")
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "text is required"}), 400
    if len(text) > reader.MAX_TEXT:
        return jsonify({"error": f"text too long (max {reader.MAX_TEXT} chars)"}), 400
    if voice is not None and not isinstance(voice, str):
        return jsonify({"error": "voice must be a string"}), 400
    reader.ENGINE.ensure_warm()
    try:
        wav, segs = reader.ENGINE.synthesize(text, voice)
    except RuntimeError as e:
        return jsonify({"error": str(e), "state": reader.ENGINE.state}), 503
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:  # noqa: BLE001 — synthesis failure → readable JSON
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500
    resp = send_file(io.BytesIO(wav), mimetype="audio/wav")
    try:  # sentence timing for the reader's sentence-level highlight
        resp.headers["X-TTS-Segs"] = json.dumps(segs)
    except (TypeError, ValueError):  # pragma: no cover — never fail the audio
        pass
    return resp


def _tts_frame(header: dict, wav: bytes) -> bytes:
    """One stream frame: uint32be len(JSON header) | header |
    uint32be len(wav) | wav bytes (0 bytes for an error frame)."""
    hj = json.dumps(header, separators=(",", ":")).encode("utf-8")
    return struct.pack(">I", len(hj)) + hj + struct.pack(">I", len(wav)) + wav


@app.route("/api/tts/stream", methods=["POST"])
def api_tts_stream():
    """Chunked piece stream for read-aloud playback: one frame per split
    piece as soon as it is synthesized, so the reader can start speaking
    without waiting for the whole paragraph."""
    payload = request.get_json(silent=True) or {}
    text = payload.get("text")
    voice = payload.get("voice")
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "text is required"}), 400
    if len(text) > reader.MAX_TEXT:
        return jsonify({"error": f"text too long (max {reader.MAX_TEXT} chars)"}), 400
    if voice is not None and not isinstance(voice, str):
        return jsonify({"error": "voice must be a string"}), 400
    reader.ENGINE.ensure_warm()
    try:
        gen = reader.ENGINE.synthesize_stream(text, voice)
        first = next(gen)  # surface engine errors BEFORE the 200 headers
    except StopIteration:
        return jsonify({"error": "empty text"}), 400
    except RuntimeError as e:
        return jsonify({"error": str(e), "state": reader.ENGINE.state}), 503
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:  # noqa: BLE001 — synthesis failure → readable JSON
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500

    def body():
        try:
            header, wav = first
            yield _tts_frame(header, wav)
            for header, wav in gen:
                yield _tts_frame(header, wav)
        except Exception as e:  # noqa: BLE001 — mid-stream failure → error frame
            yield _tts_frame({"error": f"{type(e).__name__}: {e}"}, b"")

    resp = Response(stream_with_context(body()),
                    mimetype="application/octet-stream")
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Accel-Buffering"] = "no"  # proxies: flush per frame
    return resp


# --------------------------------------------------------------------------
# TTS disk cache: pre-render chapters so read-aloud streams off disk
# --------------------------------------------------------------------------

_CACHE_CHAPTERS_MAX = 999
_CACHE_WORKERS_MAX = 4        # pre-render engine instances (0 = auto)


@app.route("/api/tts/cache/status")
def api_tts_cache_status():
    """Current/last pre-render job + total cache size (cheap; polled)."""
    return jsonify(reader.ENGINE.cache_status())


@app.route("/api/tts/cache/inspect")
def api_tts_cache_inspect():
    """Fill state of one chapter (planned pieces vs. files on disk)."""
    doc, err = _reader_doc()
    if err:
        return err
    try:
        ch = int(request.args.get("ch", "1"))
    except (TypeError, ValueError):
        return jsonify({"error": "ch must be an integer"}), 400
    voice = request.args.get("voice")
    try:
        data = reader.ENGINE.inspect_cache(doc, ch, voice)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    data.update(reader.ENGINE.cache_status())
    return jsonify(data)


@app.route("/api/tts/cache/chapters")
def api_tts_cache_chapters():
    """List cached chapter bundles for the selected book and voice."""
    doc, err = _reader_doc()
    if err:
        return err
    try:
        data = reader.ENGINE.cached_chapters(doc, request.args.get("voice"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    data.update(reader.ENGINE.cache_status())
    return jsonify(data)


@app.route("/api/tts/cache/delete", methods=["POST"])
def api_tts_cache_delete():
    """Drop one cached chapter of a book (see the reader panel).

    Deleting a chapter never touches the EPUB, the checkpoint or the job: it
    only frees that chapter's audio + index so a later pre-render (or a
    read-aloud) renders it again.
    """
    payload = request.get_json(silent=True) or {}
    doc, err = _reader_doc_for(payload.get("path", ""))
    if err:
        return err
    try:
        ch = int(payload.get("ch", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "ch must be an integer"}), 400
    voice = payload.get("voice")
    if voice is not None and not isinstance(voice, str):
        return jsonify({"error": "voice must be a string"}), 400
    try:
        data = reader.ENGINE.delete_cached_chapter(doc, ch, voice)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    data.update(reader.ENGINE.cache_status())
    return jsonify(data)


@app.route("/api/tts/cache/start", methods=["POST"])
def api_tts_cache_start():
    payload = request.get_json(silent=True) or {}
    doc, err = _reader_doc_for(payload.get("path", ""))
    if err:
        return err
    try:
        ch = int(payload.get("ch", 1))
        chapters = int(payload.get("chapters", 1))
    except (TypeError, ValueError):
        return jsonify({"error": "ch and chapters must be integers"}), 400
    total = len(doc.chapters)
    if not 1 <= ch <= total:
        return jsonify({"error": f"chapter {ch} out of range (1..{total})"}), 400
    chapters = max(1, min(chapters, _CACHE_CHAPTERS_MAX, total - ch + 1))
    voice = payload.get("voice")
    if voice is not None and not isinstance(voice, str):
        return jsonify({"error": "voice must be a string"}), 400
    # 0 = auto-scale (the job picks 1-3 engines per chapter), 1-4 = exactly that
    # many; absent keeps the server default (PYTB_TTS_WORKERS).
    workers = payload.get("workers")
    if workers is not None:
        try:
            workers = int(workers)
        except (TypeError, ValueError):
            return jsonify({"error": "workers must be an integer"}), 400
        if not 0 <= workers <= _CACHE_WORKERS_MAX:
            return jsonify({"error":
                            f"workers out of range (0..{_CACHE_WORKERS_MAX})"}), 400
    reader.ENGINE.ensure_warm()
    try:
        job = reader.ENGINE.start_cache(doc, voice, ch, chapters,
                                        book=os.path.basename(doc.path),
                                        workers=workers)
    except RuntimeError as e:
        return jsonify({"error": str(e), "state": reader.ENGINE.state}), 503
    except ValueError as e:
        return jsonify({"error": str(e)}), 409
    return jsonify({"job": job})


@app.route("/api/tts/cache/stop", methods=["POST"])
def api_tts_cache_stop():
    return jsonify(reader.ENGINE.stop_cache())


@app.route("/api/tts/cache/clear", methods=["POST"])
def api_tts_cache_clear():
    try:
        return jsonify(reader.ENGINE.clear_cache())
    except ValueError as e:
        return jsonify({"error": str(e)}), 409


# --------------------------------------------------------------------------
# Background music: plain audio files dropped into <project>/music/
# --------------------------------------------------------------------------

MUSIC_DIR = os.path.join(PROJECT_ROOT, "music")
MUSIC_EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac")


def yaml_dump(d):
    import yaml

    return yaml.safe_dump(d, allow_unicode=True, sort_keys=False)


@app.route("/images/<path:filename>")
def serve_image(filename):
    """One illustration from images/generated (and nothing else)."""
    try:
        path = _safe_path(filename, root=ILLUSTRATION_DIR, exts=ILLUSTRATION_EXTS,
                          what="image")
    except ValueError:
        abort(404)
    return send_file(path)


# --------------------------------------------------------------------------
# Output download
# --------------------------------------------------------------------------


@app.route("/download")
def download():
    """Download a finished translation (an .epub, inside the project)."""
    try:
        path = _safe_path(request.args.get("path", ""), exts=(".epub",),
                          what="path")
    except ValueError:
        abort(400)
    return send_file(path, as_attachment=True)


@app.route("/health")
def health():
    return {"status": "ok", "jobs": len(registry.jobs)}


@app.get("/api/bootstrap")
def api_bootstrap():
    locale = i18n.resolve_locale(request)
    return jsonify({
        "version": "v2",
        "locale": locale,
        "i18n": i18n.table(locale),
        "config_path": DEFAULT_CONFIG_PATH,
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


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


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
    meta = registry.load_meta(job_id)
    if meta:
        return meta
    job = registry.get(job_id)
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


def _providers_payload() -> dict:
    cfg = load_config()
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
        "config_path": DEFAULT_CONFIG_PATH,
    }


def _settings_payload(cfg: dict) -> dict:
    loc = i18n.resolve_locale(request)
    groups = config_schema.collect_groups(cfg)
    for group in groups:
        group["label_text"] = i18n.t(loc, group["label"])
        for field in group.get("fields", []):
            field["label_text"] = i18n.t(loc, field["label"])
    return {"groups": groups, "locale": loc}


def _validate_epub(path: str) -> str:
    # Browsers rewrite "\\" in a URL, so a path can arrive with forward
    # slashes: normalise before the prefix check.
    path = os.path.normpath(path) if path else ""
    if not path or not os.path.isfile(path) or not path.startswith(PROJECT_ROOT):
        raise ValueError("invalid path")
    if not path.lower().endswith(".epub"):
        raise ValueError("not an epub")
    return path


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


@app.get("/api/jobs")
def api_jobs():
    jobs = []
    for job in registry.all():
        meta = _job_meta(job.id) or job.meta()
        jobs.append(_job_payload(meta, full=False))
    return jsonify({"jobs": jobs})


@app.post("/api/jobs")
def api_job_create():
    payload = request.get_json(silent=True) or {}
    engine = str(payload.get("engine") or "").strip()
    input_path = str(payload.get("input") or "").strip()
    if not engine or not input_path:
        return jsonify({"error": "engine and input are required"}), 400

    cfg = load_config()
    if engine not in list_supported_engines(cfg):
        return jsonify({"error": f"unknown engine: {engine}"}), 400

    try:
        from_chapter = _as_int(payload.get("from_chapter"), "from_chapter")
        to_chapter = _as_int(payload.get("to_chapter"), "to_chapter")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    output = str(payload.get("output") or "").strip() or (input_path + ".translated.epub")
    params = {
        "engine": engine,
        "input": input_path,
        "output": output,
        "config_path": str(payload.get("config_path") or "").strip() or DEFAULT_CONFIG_PATH,
        "from_chapter": from_chapter,
        "to_chapter": to_chapter,
        "from_lang": str(payload.get("from_lang") or "EN"),
        "to_lang": str(payload.get("to_lang") or "VI"),
        "description": str(payload.get("description") or "").strip() or None,
        "model": str(payload.get("model") or "").strip() or None,
        "openai_batch": _as_bool(payload.get("openai_batch")),
        "reset_checkpoint": _as_bool(payload.get("reset_checkpoint")),
        "disable_resume": _as_bool(payload.get("disable_resume")),
        "tts_disk_cache": _as_bool(payload.get("tts_disk_cache")),
        "tts_voice": str(payload.get("tts_voice") or "").strip() or None,
        # Allowed pre-cache window for the TTS pre-render that follows the job.
        "tts_precache_from": _as_optional_positive_int(payload.get("tts_precache_from")),
        "tts_precache_to": _as_optional_positive_int(payload.get("tts_precache_to")),
        "global_rules_path": str(payload.get("global_rules_path") or "").strip() or None,
        "segment_max_chars": _as_optional_positive_int(payload.get("segment_max_chars")),
        "segment_max_segments": _as_optional_positive_int(payload.get("segment_max_segments")),
    }
    error = _job_paths_error(params) or _precache_range_error(params)
    if error:
        return jsonify({"error": error}), 400
    job = registry.create(params)
    core_runner.start_job(registry, job)
    meta = _job_meta(job.id) or job.meta()
    return jsonify({"job": _job_payload(meta)}), 201


@app.get("/api/jobs/<job_id>")
def api_job(job_id: str):
    meta = _job_meta(job_id)
    if not meta:
        return jsonify({"error": "job not found"}), 404
    return jsonify({"job": _job_payload(meta)})


@app.get("/api/jobs/<job_id>/state")
def api_job_state(job_id: str):
    meta = _job_meta(job_id)
    if not meta:
        return jsonify({"error": "job not found"}), 404
    return jsonify({
        "progress": meta.get("progress") or {},
        "status": meta.get("status"),
        "result": meta.get("result"),
        "error": meta.get("error"),
    })


@app.get("/api/jobs/<job_id>/chapters")
def api_job_chapters(job_id: str):
    """Per-chapter view of a job: title, length, done?, cached audio?

    The job page could say "chapter 232" but not *which* chapter that was, how
    long it is, or whether its audio was already rendered -- so a chapter that
    failed had to be hunted down in the log. One row per chapter fixes that and
    gives the "re-translate from here" button its starting point.

    Everything is read from data that already exists (the EPUB's own chapter
    index, the checkpoint, the TTS manifest); nothing is recomputed, and the
    EPUB parse is cached by ``reader.load_book``.
    """
    meta = _job_meta(job_id)
    if not meta:
        return jsonify({"error": "job not found"}), 404

    params = meta.get("params") or {}
    progress = meta.get("progress") or {}
    source = str(params.get("input") or "")
    output = str(params.get("output") or "")

    def _last_completed() -> int:
        value = 0
        try:
            value = int(progress.get("last_completed") or 0)
        except (TypeError, ValueError):
            value = 0
        # The checkpoint outlives the job record: a restart or a page reload
        # must not lose the fact that chapters 1..N are translated.
        checkpoint = book_store._read_checkpoint(output + ".checkpoint.json") if output else None
        if isinstance(checkpoint, dict):
            try:
                value = max(value, int(checkpoint.get("last_completed_chapter") or 0))
            except (TypeError, ValueError):
                pass
        return value

    last_completed = _last_completed()
    chapters: list[dict] = []
    error = None
    book_path = output if output and os.path.exists(output) else source
    if book_path and os.path.exists(book_path):
        try:
            doc = reader.load_book(book_path)
            chapters = [
                {
                    "n": int(item.get("n") or 0),
                    "title": str(item.get("title") or ""),
                    "chars": int(item.get("chars") or 0),
                }
                for item in doc.chapters
            ]
        except Exception as exc:  # noqa: BLE001 - a broken EPUB is a 200 + note
            error = str(exc)

    voice = None
    audio: dict[int, dict] = {}
    disk = getattr(reader.ENGINE, "disk", None)
    try:
        # The engine only learns its default voice once the model is loaded, so
        # an early page load falls back to the job's own voice and then to the
        # preferred one -- the same key the pre-render wrote its bundles under.
        voice = reader.ENGINE.resolve_voice(params.get("tts_voice") or None)
        if not voice:
            voice = params.get("tts_voice") or getattr(reader, "_PREFERRED_VOICE", None)
        if disk is not None and chapters:
            row_book = os.path.basename(output or book_path or "")
            for row in disk.cached_chapters(row_book, voice):
                audio[int(row["n"])] = row
    except Exception:  # noqa: BLE001 - the audio column is optional
        audio = {}

    total = len(chapters) or int(progress.get("total_chapters") or 0)
    rows = [
        {
            "n": item["n"],
            "title": item["title"],
            "chars": item["chars"],
            "translated": item["n"] <= last_completed,
            "audio_pieces": int((audio.get(item["n"]) or {}).get("cached") or 0),
            "audio_bytes": int((audio.get(item["n"]) or {}).get("bytes") or 0),
        }
        for item in chapters
    ]
    return jsonify({
        "job": job_id,
        "status": meta.get("status"),
        "total": total,
        "from_chapter": params.get("from_chapter"),
        "to_chapter": params.get("to_chapter") or total or None,
        "last_completed": last_completed,
        "voice": voice,
        "book": os.path.basename(book_path or ""),
        "error": error,
        "chapters": rows,
    })


@app.patch("/api/jobs/<job_id>")
def api_job_update(job_id: str):
    job = _live_job(job_id)
    if not job:
        return jsonify({"error": "job not found"}), 404
    if job.status not in ("stopped", "interrupted", "error"):
        return jsonify({"error": f"cannot edit a {job.status} job"}), 409

    payload = request.get_json(silent=True) or {}
    allowed = {
        "engine", "model", "input", "output", "from_chapter", "to_chapter",
        "from_lang", "to_lang", "description", "openai_batch",
        "reset_checkpoint", "disable_resume", "tts_disk_cache",
        "tts_voice",
        "global_rules_path", "config_path",
        # Set when the job was created; without them a job that carries them
        # could never be saved (the editor sends the params it was given).
        "segment_max_chars", "segment_max_segments",
        "tts_precache_from", "tts_precache_to",
    }
    unknown = sorted(set(payload) - allowed)
    if unknown:
        return jsonify({"error": f"unsupported job properties: {', '.join(unknown)}"}), 400

    params = dict(job.params)
    if "engine" in payload:
        engine = str(payload.get("engine") or "").strip()
        if engine not in list_supported_engines(load_config()):
            return jsonify({"error": f"unknown engine: {engine}"}), 400
        params["engine"] = engine
    for key in allowed - {"engine"}:
        if key not in payload:
            continue
        value = payload[key]
        if key in {"from_chapter", "to_chapter"}:
            try:
                value = _as_int(value, key)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
        elif key in {"segment_max_chars", "segment_max_segments",
                     "tts_precache_from", "tts_precache_to"}:
            # Same coercion as job creation: blank / 0 / junk = unset.
            value = _as_optional_positive_int(value)
        elif key in {
            "openai_batch", "reset_checkpoint", "disable_resume", "tts_disk_cache",
        }:
            value = _as_bool(value)
        elif key in {
            "model", "description", "global_rules_path", "config_path", "tts_voice",
        }:
            value = str(value or "").strip() or None
        elif key in {"input", "output", "from_lang", "to_lang"}:
            value = str(value or "").strip()
        params[key] = value

    if not params.get("input"):
        return jsonify({"error": "input is required"}), 400
    error = _job_paths_error(params) or _precache_range_error(params)
    if error:
        return jsonify({"error": error}), 400
    if not params.get("output"):
        return jsonify({"error": "output is required"}), 400
    job.params = params
    job.stop_requested = False
    registry.save(job)
    meta = _job_meta(job_id) or job.meta()
    return jsonify({"job": _job_payload(meta)})


@app.post("/api/jobs/<job_id>/stop")
def api_job_stop(job_id: str):
    job = _live_job(job_id)
    if not job:
        return jsonify({"error": "job not found"}), 404
    registry.request_stop(job)
    proc = core_runner.request_hard_stop(job_id)
    if proc is not None:
        proc.join(timeout=2)
        core_runner._PROCS.pop(job_id, None)
        meta = registry.load_meta(job_id) or {}
        if meta.get("status") in ("running", "queued"):
            job.status = "stopped"
            registry.save(job)
    meta = _job_meta(job_id) or job.meta()
    return jsonify({"job": _job_payload(meta)})


@app.delete("/api/jobs/<job_id>")
def api_job_delete(job_id: str):
    """Forget one job (record + log). Output EPUB/checkpoint are kept."""
    job = _live_job(job_id)
    meta = _job_meta(job_id)
    if job is None and not meta:
        return jsonify({"error": "job not found"}), 404
    status = job.status if job is not None else (meta or {}).get("status")
    if status in ("running", "queued"):
        return jsonify({"error": f"cannot delete a {status} job, stop it first"}), 409
    if not registry.delete(job_id):
        return jsonify({"error": "job not found"}), 404
    return jsonify({"deleted": job_id})


@app.post("/api/jobs/<job_id>/resume")
def api_job_resume(job_id: str):
    job = _live_job(job_id)
    if not job:
        return jsonify({"error": "job not found"}), 404
    # A record left at "running" by a worker that no longer exists is a dead
    # run, not a live one: take it over instead of refusing to resume.
    _takeover_stale_run(job)
    if job.status not in ("stopped", "interrupted", "error"):
        # Return the live state with the refusal so a page holding a stale
        # "stopped" snapshot can refresh itself instead of retrying forever.
        meta = _job_meta(job_id) or job.meta()
        return jsonify({
            "error": f"cannot resume a {job.status} job",
            "job": _job_payload(meta),
        }), 409
    job.stop_requested = False
    registry.clear_stop_request(job_id)
    job.error = None
    job.result = None
    job.progress = {}
    job.events = []
    params = dict(job.params)
    params["reset_checkpoint"] = False
    params["disable_resume"] = False
    job.params = params
    job.status = "running"
    registry.save(job)
    core_runner.start_job(registry, job)
    meta = _job_meta(job_id) or job.meta()
    return jsonify({"job": _job_payload(meta)})


# ---------------------------------------------------------------------------
# API keys / providers
# ---------------------------------------------------------------------------


@app.get("/api/config/keys")
def api_keys():
    return jsonify(_providers_payload())


@app.put("/api/config/keys")
def api_keys_save():
    payload = request.get_json(silent=True) or {}
    providers = payload.get("providers") or []
    if isinstance(providers, dict):
        providers = [
            {"name": name, **(value if isinstance(value, dict) else {})}
            for name, value in providers.items()
        ]
    if not isinstance(providers, list):
        return jsonify({"error": "providers must be a list"}), 400

    cfg = load_config()
    supported = set(list_supported_engines(cfg))
    new_cfg = copy.deepcopy(cfg)
    for provider in providers:
        if not isinstance(provider, dict):
            continue
        name = str(provider.get("name") or "").strip()
        if name not in supported:
            return jsonify({"error": f"unknown provider: {name}"}), 400
        sec = new_cfg.get(name)
        if not isinstance(sec, dict):
            sec = {}
        key_value = str(provider.get("api_key") or "").strip()
        if key_value and key_value != "********":
            sec["api_key"] = key_value
        if "base_url" in provider and provider.get("base_url") is not None:
            sec["base_url"] = str(provider.get("base_url") or "").strip()
        if "model" in provider and provider.get("model") is not None:
            sec["model"] = str(provider.get("model") or "").strip()
        if provider.get("clear_models"):
            sec["models"] = []
        elif "models" in provider and provider.get("models") is not None:
            raw_models = provider.get("models")
            if isinstance(raw_models, str):
                raw_models = [
                    line.strip() for line in raw_models.splitlines() if line.strip()
                ]
            if isinstance(raw_models, list):
                sec["models"] = [str(item).strip() for item in raw_models if str(item).strip()]
        new_cfg[name] = sec
    problem = _guard_endpoints(cfg, new_cfg)
    if problem:
        return jsonify({"error": problem}), 400
    save_config_dict(new_cfg)
    return jsonify(_providers_payload())


@app.post("/api/config/keys/providers")
def api_provider_add():
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name") or "").strip()
    base_url = str(payload.get("base_url") or "").strip()
    api_key = str(payload.get("api_key") or "").strip()
    model = str(payload.get("model") or "").strip()
    cfg = load_config()

    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        return jsonify({"error": "provider name may only contain A-Z, a-z, 0-9, _ and -"}), 400
    if name in RESERVED_CONFIG_SECTIONS:
        return jsonify({"error": f"provider name is reserved: {name}"}), 400
    if name in cfg:
        return jsonify({"error": f"provider already exists: {name}"}), 409
    if not base_url:
        return jsonify({"error": "base_url is required"}), 400

    sec = {"type": "openai_compatible", "base_url": base_url, "timeout_seconds": 240}
    if api_key:
        sec["api_key"] = api_key
    if model:
        sec["model"] = model
    cfg[name] = sec
    problem = _guard_endpoints(load_config(), cfg)
    if problem:
        return jsonify({"error": problem}), 400
    save_config_dict(cfg)
    return jsonify(_providers_payload()), 201


@app.delete("/api/config/keys/providers/<name>")
def api_provider_remove(name: str):
    cfg = load_config()
    sec = cfg.get(name)
    if name in RESERVED_CONFIG_SECTIONS or not (
        isinstance(sec, dict) and sec.get("type") == "openai_compatible"
    ):
        return jsonify({"error": "cannot remove built-in or unknown provider"}), 400
    cfg.pop(name, None)
    save_config_dict(cfg)
    return jsonify(_providers_payload())


@app.get("/api/config/models")
def api_models():
    engine = request.args.get("engine", "")
    cfg = load_config()
    if engine not in list_supported_engines(cfg):
        return jsonify({"error": "unknown engine"}), 400
    return jsonify(fetch_models(cfg, engine))


# ---------------------------------------------------------------------------
# GUI settings / advanced YAML / Discord
# ---------------------------------------------------------------------------


@app.get("/api/config/settings")
def api_settings():
    return jsonify(_settings_payload(load_config()))


@app.put("/api/config/settings")
def api_settings_save():
    payload = request.get_json(silent=True) or {}
    values = payload.get("values", payload)
    if not isinstance(values, dict):
        return jsonify({"error": "values must be an object"}), 400
    cfg = load_config()
    loc = i18n.resolve_locale(request)
    new_cfg, errors = config_schema.apply_form(copy.deepcopy(cfg), values, loc)
    if errors:
        return jsonify({"error": "invalid settings", "errors": errors, "groups": _settings_payload(new_cfg)["groups"]}), 400
    problem = _guard_endpoints(cfg, new_cfg)
    if problem:
        return jsonify({"error": problem}), 400
    save_config_dict(new_cfg)
    return jsonify({"ok": True, **_settings_payload(new_cfg)})


@app.get("/api/config")
def api_config():
    return jsonify({
        "text": yaml_dump(mask_config(load_config())),
        "config_path": DEFAULT_CONFIG_PATH,
    })


@app.put("/api/config")
def api_config_save():
    payload = request.get_json(silent=True) or {}
    text = payload.get("text")
    if not isinstance(text, str):
        return jsonify({"error": "text is required"}), 400
    try:
        import yaml

        incoming = yaml.safe_load(text)
    except Exception as exc:  # noqa: BLE001 - YAML errors are user-facing
        return jsonify({"error": str(exc)}), 400
    if isinstance(incoming, dict):
        problem = _guard_endpoints(load_config(), incoming)
        if problem:
            return jsonify({"error": problem}), 400
    try:
        save_config_text(text)
    except Exception as exc:  # noqa: BLE001 - YAML errors are user-facing
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "text": yaml_dump(mask_config(load_config()))})


@app.post("/api/config/test-discord")
def api_test_discord():
    from translator.discord_notifier import DiscordNotifier

    cfg = load_config()
    discord_cfg = cfg.get("discord", {}) if isinstance(cfg, dict) else {}
    url = discord_cfg.get("webhook_url", "")
    mention = str(discord_cfg.get("mention_user_id", "")).strip() or None
    ok = DiscordNotifier.send_test_message(webhook_url=url, mention_user_id=mention)
    return jsonify({"success": bool(ok)})


# ---------------------------------------------------------------------------
# Illustrations / preview / misc
# ---------------------------------------------------------------------------


@app.get("/api/illustrations")
def api_illustrations():
    images = []
    if os.path.isdir(ILLUSTRATION_DIR):
        for name in sorted(os.listdir(ILLUSTRATION_DIR)):
            if name.lower().endswith(ILLUSTRATION_EXTS):
                images.append({"name": name, "url": f"/images/{name}"})
    return jsonify({"images": images, "dir": ILLUSTRATION_DIR})


@app.get("/api/books/cover")
def api_book_cover():
    """Cover art with a real placeholder for books without a cover.

    The v1 endpoint answers 404 for covers that do not exist, which is fine
    for the server-rendered library but produces a burst of browser console
    errors when a grid of 60 cards mounts.  Returning the placeholder with a
    200 keeps the v2 library quiet while preserving the same caching policy.
    """
    path = request.args.get("path", "")
    try:
        _validate_epub(path)
    except ValueError:
        return send_from_directory(DIST, "cover-placeholder.svg", max_age=3600)
    cover = get_cover(path)
    if not cover:
        return send_from_directory(DIST, "cover-placeholder.svg", max_age=3600)
    data, mime = cover
    return send_file(io.BytesIO(data), mimetype=mime, max_age=3600)


@app.get("/api/books/preview")
def api_book_preview():
    path = request.args.get("path", "")
    try:
        _validate_epub(path)
        chapter = int(request.args.get("chapter", "1"))
        max_chars = int(request.args.get("max_chars", "4000"))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        text, total = book_store.preview_chapter(path, chapter, max_chars)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({
        "path": path,
        "chapter": chapter,
        "total": total,
        "shown": len(text),
        "text": text,
    })


@app.get("/api/reader/chapter")
def api_reader_chapter():
    """Chapter items for v2 TTS/search clients (same backend as v1)."""
    path = request.args.get("path", "")
    try:
        _validate_epub(path)
        n = int(request.args.get("n", "1"))
        doc = reader.load_book(path)
        chapter = doc.chapter(n)
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"{type(exc).__name__}: {exc}"}), 422
    reader.ENGINE.note_chapter(doc.path, n)
    return jsonify(chapter)


@app.route("/api/jobs/<job_id>/stream")
def api_job_stream(job_id):
    job = registry.get(job_id)
    if not job:
        abort(404)

    log_path = registry._log_path(job_id)

    LOG_BATCH_SIZE = 100  # send log lines in batches to avoid O(n²) DOM updates
    HEARTBEAT_SECONDS = 10

    def gen():
        # Let EventSource retry quickly after a server restart/background freeze.
        yield "retry: 2000\n\n"
        # Send only the tail on connect: the on-disk log is never truncated,
        # so resending it whole would flood the client on every page load.
        # Afterwards follow the file by byte position (O(new bytes) per tick
        # instead of re-reading the whole file).
        pos = 0
        if os.path.exists(log_path):
            try:
                with open(log_path, encoding="utf-8") as f:
                    tail = f.read().splitlines()[-LOG_TAIL_LINES:]
                # Send log tail in batches to avoid overwhelming the client
                for i in range(0, len(tail), LOG_BATCH_SIZE):
                    batch = tail[i : i + LOG_BATCH_SIZE]
                    yield "data: " + json.dumps(
                        {"type": "log_batch", "lines": batch}, ensure_ascii=False
                    ) + "\n\n"
                pos = os.path.getsize(log_path)
            except Exception:  # noqa: BLE001
                pos = 0
        last_payload = None
        last_emit = time.time()
        while True:
            # Read state from disk so it works for both the thread worker (which
            # shares memory but also persists) and a subprocess worker (which
            # only shares the JSON / .log files).
            meta = registry.load_meta(job_id) or {}
            status = meta.get("status")
            prog = meta.get("progress") or {}
            result = meta.get("result")
            error = meta.get("error")

            lines = []
            if os.path.exists(log_path):
                try:
                    size = os.path.getsize(log_path)
                    if size < pos:
                        pos = 0  # file shrank; start over
                    if size > pos:
                        with open(log_path, encoding="utf-8") as f:
                            f.seek(pos)
                            lines = f.read().splitlines()
                        pos = size
                except Exception:  # noqa: BLE001
                    lines = []

            emitted = False
            if lines:
                # Send incremental log lines in batches
                for i in range(0, len(lines), LOG_BATCH_SIZE):
                    batch = lines[i : i + LOG_BATCH_SIZE]
                    yield "data: " + json.dumps(
                        {"type": "log_batch", "lines": batch}, ensure_ascii=False
                    ) + "\n\n"
                emitted = True

            # Progress carries the full current chunk (source + translation),
            # which can be large. Only send it when it actually changed; an
            # unchanged 0.7s tick costs a tiny heartbeat instead of a repeated
            # chapter-sized payload.
            payload = {
                "type": "progress",
                "progress": prog,
                "status": status,
                "result": result,
                "error": error,
            }
            payload_json = json.dumps(payload, ensure_ascii=False)
            if payload_json != last_payload:
                yield "data: " + payload_json + "\n\n"
                last_payload = payload_json
                emitted = True

            if emitted:
                last_emit = time.time()
            elif time.time() - last_emit >= HEARTBEAT_SECONDS:
                # A real event (not just an SSE comment) so the client's
                # watchdog can distinguish "quiet" from "silently dead".
                yield 'data: {"type": "ping"}\n\n'
                last_emit = time.time()

            if status in ("done", "error", "stopped", "interrupted"):
                yield "data: " + json.dumps(
                    {"type": "end", "status": status}, ensure_ascii=False
                ) + "\n\n"
                break
            time.sleep(0.7)

    return Response(
        gen(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# --------------------------------------------------------------------------
# Single-page app
# --------------------------------------------------------------------------


def _spa_index():
    """The app shell. Every client route renders it and React Router decides."""
    path = os.path.join(DIST, "index.html")
    if not os.path.isfile(path):
        return jsonify({
            "error": "WebUI chưa build.",
            "hint": "cd frontend && npm run build",
        }), 503
    response = send_from_directory(DIST, "index.html")
    response.headers["Cache-Control"] = "no-cache"
    return response


# Old v1 pages that moved to a different client route. Everything else
# (/read, /jobs/<id>, /config, /illustrations, …) is already a client route.
_LEGACY_PAGES = {
    "/books": "/library",
    "/config/keys": "/keys",
}


@app.get("/")
def spa_root():
    return _spa_index()


@app.get("/v2")
@app.get("/v2/")
@app.get("/v2/<path:path>")
def legacy_v2(path: str = ""):
    """The app used to live under /v2. Keep old links and the PWA scope alive."""
    query = request.query_string.decode("utf-8")
    target = "/" + path.lstrip("/")
    if target == "/":
        target = "/"
    return redirect(f"{target}{'?' + query if query else ''}", code=302)


@app.route("/api/<path:path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def api_not_found(path: str):
    """Unknown API path: JSON 404 for every method, never the app shell."""
    return jsonify({"error": f"unknown endpoint: /api/{path}"}), 404


@app.get("/<path:path>")
def spa_or_asset(path: str):
    """Built assets are files; every other path is a client route.

    Flask matches more specific rules first, so /api/… and /static/… never
    reach this handler."""
    target = os.path.realpath(os.path.join(DIST, path))
    if target.startswith(os.path.realpath(DIST) + os.sep) and os.path.isfile(target):
        # The worker and the manifest live next to index.html, not in assets/.
        max_age = 0 if path in ("sw.js",) else None
        return send_from_directory(DIST, path, max_age=max_age)
    return _spa_index()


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
    scope = "local only" if host in ("127.0.0.1", "localhost") else "LAN reachable"
    print(f"Web UI running at http://127.0.0.1:5000  ({scope})")
    app.run(host=host, port=5000, debug=False, use_reloader=False, threaded=True,
            request_handler=_ProbeQuietHandler)
