"""Path safety: resolve, prove containment, and validate every path a job
carries before a worker sees it."""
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


from webui import runtime


def _job_roots() -> list:
    """Folders a job may read from and write to.

    The project (books, output) and the OS temp folder (tests, throwaway runs)
    plus anything in PYTB_JOB_ROOTS. Nothing else: ``output`` used to be an
    arbitrary write target.
    """
    roots = [runtime.project_root(), tempfile.gettempdir()]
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

def _safe_path(value, *, root: str | None = None, exts=(), must_exist: bool = True,
               what: str = "path") -> str:
    """Resolve a client path and prove it stays inside ``root``.

    A string prefix test cannot do this. ``/images`` and ``/download`` used to
    compare ``startswith`` on a path that still contained "..", so a backslash
    plus two dots read any file on the disk — including config.yaml with the
    provider keys. realpath collapses the dots (and symlinks) and commonpath
    then proves containment.
    """
    root = runtime.project_root() if root is None else root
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

    if os.path.normcase(os.path.realpath(inp)) == os.path.normcase(os.path.realpath(out)):
        # The worker rewrites the output after every chapter, from the input.
        return "output must be a different file from input"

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
