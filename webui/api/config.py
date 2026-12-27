"""config API routes."""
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

from webui import runtime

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

bp = Blueprint('config', __name__)
from webui.outbound import _guard_endpoints
from webui.services import RESERVED_CONFIG_SECTIONS, _providers_payload, _settings_payload, yaml_dump


def _save_config_dict(cfg: dict, **kwargs):
    """Save through the runtime seam; a refused save is a 400, not a 500."""
    try:
        runtime.get("save_config_dict")(cfg, **kwargs)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return None


@bp.get("/api/config/keys")
def api_keys():
    return jsonify(_providers_payload())

@bp.put("/api/config/keys")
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

    cfg = runtime.get("load_config")()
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
    refused = _save_config_dict(new_cfg)
    if refused is not None:
        return refused
    return jsonify(_providers_payload())

@bp.post("/api/config/keys/providers")
def api_provider_add():
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name") or "").strip()
    base_url = str(payload.get("base_url") or "").strip()
    api_key = str(payload.get("api_key") or "").strip()
    model = str(payload.get("model") or "").strip()
    cfg = runtime.get("load_config")()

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
    problem = _guard_endpoints(runtime.get("load_config")(), cfg)
    if problem:
        return jsonify({"error": problem}), 400
    refused = _save_config_dict(cfg)
    if refused is not None:
        return refused
    return jsonify(_providers_payload()), 201

@bp.delete("/api/config/keys/providers/<name>")
def api_provider_remove(name: str):
    cfg = runtime.get("load_config")()
    sec = cfg.get(name)
    if name in RESERVED_CONFIG_SECTIONS or not (
        isinstance(sec, dict) and sec.get("type") == "openai_compatible"
    ):
        return jsonify({"error": "cannot remove built-in or unknown provider"}), 400
    cfg.pop(name, None)
    refused = _save_config_dict(cfg, allow_remove=[name])
    if refused is not None:
        return refused
    return jsonify(_providers_payload())

@bp.get("/api/config/models")
def api_models():
    engine = request.args.get("engine", "")
    cfg = runtime.get("load_config")()
    if engine not in list_supported_engines(cfg):
        return jsonify({"error": "unknown engine"}), 400
    return jsonify(runtime.get("fetch_models")(cfg, engine))

@bp.get("/api/config/settings")
def api_settings():
    return jsonify(_settings_payload(runtime.get("load_config")()))

@bp.put("/api/config/settings")
def api_settings_save():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not payload:
        # A broken or missing body used to count as a form with every box empty.
        return jsonify({"error": "a JSON object with the settings is required"}), 400
    values = payload.get("values", payload)
    if not isinstance(values, dict):
        return jsonify({"error": "values must be an object"}), 400
    cfg = runtime.get("load_config")()
    loc = i18n.resolve_locale(request)
    new_cfg, errors = config_schema.apply_form(copy.deepcopy(cfg), values, loc)
    if errors:
        return jsonify({"error": "invalid settings", "errors": errors, "groups": _settings_payload(new_cfg)["groups"]}), 400
    problem = _guard_endpoints(cfg, new_cfg)
    if problem:
        return jsonify({"error": problem}), 400
    refused = _save_config_dict(new_cfg)
    if refused is not None:
        return refused
    return jsonify({"ok": True, **_settings_payload(new_cfg)})

@bp.get("/api/config")
def api_config():
    return jsonify({
        "text": yaml_dump(runtime.get("mask_config")(runtime.get("load_config")())),
        "config_path": runtime.default_config_path(),
    })

@bp.put("/api/config")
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
        problem = _guard_endpoints(runtime.get("load_config")(), incoming)
        if problem:
            return jsonify({"error": problem}), 400
    try:
        runtime.get("save_config_text")(text)
    except Exception as exc:  # noqa: BLE001 - YAML errors are user-facing
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "text": yaml_dump(runtime.get("mask_config")(runtime.get("load_config")()))})

@bp.post("/api/config/test-discord")
def api_test_discord():
    from pytb.discord_notifier import DiscordNotifier

    cfg = runtime.get("load_config")()
    discord_cfg = cfg.get("discord", {}) if isinstance(cfg, dict) else {}
    url = discord_cfg.get("webhook_url", "")
    mention = str(discord_cfg.get("mention_user_id", "")).strip() or None
    ok = DiscordNotifier.send_test_message(webhook_url=url, mention_user_id=mention)
    return jsonify({"success": bool(ok)})
