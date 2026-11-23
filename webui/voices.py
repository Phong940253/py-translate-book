"""Cloned read-aloud voices: upload a reference clip, list them, delete them.

The model work lives in ``pytb.tts``; this module only translates HTTP into
``ENGINE.add_custom_voice`` / ``remove_custom_voice`` and keeps the response
shapes the frontend expects. Mutating routes are owner-only by default: the
guard rejects unsafe methods outside ``READER_WRITES``.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from pytb import tts
from pytb.tts import voicestore

voices_bp = Blueprint("voices", __name__, url_prefix="/api/tts/voices/custom")


@voices_bp.get("")
def api_custom_voices():
    """Stored clones (readable while the engine warms up: it reads the manifest)."""
    return jsonify({"voices": voicestore.list_voices()})


@voices_bp.post("")
def api_custom_voice_add():
    """Clone a voice from ``file`` (audio) and optional ``name``."""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify({"error": "Chưa chọn file audio."}), 400
    label = (request.form.get("name") or "").strip()
    payload = upload.read(voicestore.MAX_BYTES + 1)
    if len(payload) > voicestore.MAX_BYTES:
        return jsonify({"error": f"File lớn hơn {voicestore.MAX_BYTES // (1024 * 1024)} MB."}), 400
    tts.ENGINE.ensure_warm()
    try:
        voice = tts.ENGINE.add_custom_voice(label, payload)
    except voicestore.VoiceError as exc:
        return jsonify({"error": str(exc)}), 400
    except RuntimeError as exc:      # engine still loading / failed
        return jsonify({"error": str(exc), "state": tts.ENGINE.state}), 503
    return jsonify({"voice": voice}), 201


@voices_bp.delete("/<voice_id>")
def api_custom_voice_delete(voice_id: str):
    """Forget a clone. Rendered audio of that voice is left in the cache."""
    try:
        removed = tts.ENGINE.remove_custom_voice(voice_id)
    except voicestore.VoiceError as exc:
        return jsonify({"error": str(exc)}), 404
    return jsonify({"removed": removed})
