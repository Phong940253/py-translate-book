"""Endpoint safety: refuse provider/webhook URLs that point at link-local
or cloud-metadata hosts."""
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
import socket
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




_ALLOW_PRIVATE_ENDPOINTS_ENV = "PYTB_ALLOW_PRIVATE_ENDPOINTS"

_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localdomain", ".localhost")

_METADATA_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}

#: Public DNS names that answer with whatever address is written in them
#: (10.0.0.1.nip.io), or always with loopback.
_WILDCARD_DNS = ("nip.io", "sslip.io", "xip.io", "localtest.me", "lvh.me")


def _host_address(host: str):
    """The address ``host`` spells out, or ``None`` for a real name.

    ``http://2852039166/``, ``http://127.1/`` and ``http://0x7f.1/`` are not
    addresses to ``ipaddress`` but are to the C library that connects.
    """
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            address = ipaddress.ip_address(socket.inet_aton(host))
        except (OSError, ValueError):
            return None
    return getattr(address, "ipv4_mapped", None) or address


def _endpoint_key(url: str) -> str:
    """``host:port`` for comparing endpoints (scheme ignored)."""
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    host = (parsed.hostname or "").lower().rstrip(".")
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

    Names are not resolved: the answer can change between this check and the
    request, and a save must work offline. Only the well-known services that turn
    a name into any address are refused.
    """
    raw = str(url or "").strip()
    if not raw:
        return None
    parsed = urllib.parse.urlsplit(raw if "://" in raw else "http://" + raw)
    if parsed.scheme not in ("http", "https"):
        return "only http(s) endpoints are supported"
    # A trailing dot is the same host to DNS ("metadata.google.internal.").
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return "endpoint has no host"
    try:
        parsed.port
    except ValueError:
        return "endpoint has an invalid port"
    if host in _METADATA_HOSTS or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return f"{host} is a cloud-metadata or local-only host and is refused"

    address = _host_address(host)
    if address is not None:
        if address.is_link_local or address.is_multicast or address.is_unspecified:
            return f"{host} is a link-local/unspecified address and is refused"
        private = address.is_loopback or address.is_private
    else:
        private = host == "localhost" or any(
            host == name or host.endswith("." + name) for name in _WILDCARD_DNS)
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
