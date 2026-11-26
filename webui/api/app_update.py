"""Published APK releases, so the app can update itself from the server it already talks to.

The phone cannot install anything silently (Android reserves that for privileged
and device-owner apps), but it *can* download the next APK from this server and
hand it to ``PackageInstaller`` for one confirmation tap. That only works if the
server knows what the newest build is, which is what these two routes answer.

``GET version`` and ``GET apk/<name>`` are deliberately dumb: the directory
listing is the truth, and ``release.json`` is only a sidecar with the numbers the
file name cannot carry (version code, release notes). A hand-copied APK therefore
still publishes itself — with ``versionCode: null``, which the client reads as
"compare the version names instead". Nothing here is cached by the browser:
a release that is already replaced must not be offered again.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading

from flask import Blueprint, Response, jsonify, request

from pytb import paths
import webui.tts_audio as tts_audio

bp = Blueprint("app_update", __name__)

#: The name ``build.gradle`` writes (``outputFileName``). The version is the whole
#: contract here: it is the only thing a bare APK file tells us.
_APK_RX = re.compile(r"^py-translate-book-(?P<version>\d+(?:\.\d+)*)\.apk$")
_MANIFEST = "release.json"
_MIME = "application/vnd.android.package-archive"

#: sha256 of a 6 MB APK costs ~10 ms; remember it per (name, size, mtime) so a
#: phone that retries a download does not re-hash the file on every request.
_SHA_CACHE: dict[tuple, str] = {}
_SHA_LOCK = threading.Lock()


def _version_tuple(version: str) -> tuple:
    """``"1.6"`` -> ``(1, 6)``; comparable, so "1.10" sorts above "1.9"."""
    parts = [int(piece) for piece in version.split(".") if piece.isdigit()]
    return tuple(parts) or (0,)


def _read_manifest() -> dict:
    """``release.json`` if it is there and readable — never a reason to fail."""
    try:
        with open(os.path.join(paths.APP_DIR, _MANIFEST), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _sha256(path: str, key: tuple) -> str:
    with _SHA_LOCK:
        known = _SHA_CACHE.get(key)
    if known:
        return known
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    value = digest.hexdigest()
    with _SHA_LOCK:
        _SHA_CACHE[key] = value
    return value


def releases() -> list[dict]:
    """Every published APK in ``paths.APP_DIR``, newest version last."""
    manifest = _read_manifest()
    notes = manifest.get("notes") if isinstance(manifest.get("notes"), str) else ""
    found = []
    try:
        names = os.listdir(paths.APP_DIR)
    except OSError:
        return []
    for name in names:
        match = _APK_RX.match(name)
        if not match:
            continue
        path = os.path.join(paths.APP_DIR, name)
        try:
            stat = os.stat(path)
        except OSError:
            continue
        version = match.group("version")
        # The sidecar belongs to one version: notes for 1.6 must not be attached
        # to a 1.5 that is still lying around, or the sheet offers old news.
        mine = version == str(manifest.get("versionName") or "")
        code = manifest.get("versionCode") if mine else None
        found.append({
            "versionName": version,
            "versionCode": int(code) if isinstance(code, int) else None,
            "size": stat.st_size,
            "sha256": _sha256(path, (name, stat.st_size, stat.st_mtime_ns)),
            "notes": notes if mine and notes else "",
            "releasedAt": (manifest.get("releasedAt") if mine
                           else None) or None,
            "apk": "/api/app/apk/" + name,
        })
    found.sort(key=lambda item: _version_tuple(item["versionName"]))
    return found


def latest() -> dict | None:
    return (releases() or [None])[-1]


@bp.get("/api/app/version")
def api_app_version():
    """Newest published build, or 404 when this server has never released one."""
    release = latest()
    if release is None:
        return jsonify({"error": "no release published"}), 404
    response = jsonify(release)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/api/app/apk/<name>")
def api_app_apk(name: str):
    """Stream one APK, honouring ``Range`` (the phone resumes a dropped download)."""
    if not _APK_RX.match(name):
        return jsonify({"error": "unknown apk"}), 404
    root = os.path.realpath(paths.APP_DIR)
    path = os.path.realpath(os.path.join(root, name))
    # `commonpath`, not `startswith`: "py-translate-book-1.6.apk2" is not ours.
    if os.path.commonpath([root, path]) != root or not os.path.isfile(path):
        return jsonify({"error": "unknown apk"}), 404
    size = os.path.getsize(path)
    wanted = tts_audio.parse_range(request.headers.get("Range"), size)
    if wanted is False:
        return Response(status=416, headers={"Content-Range": "bytes */%d" % size,
                                             "Accept-Ranges": "bytes"})
    start, end = wanted if wanted else (0, size - 1)
    headers = {
        "Content-Type": _MIME,
        "Accept-Ranges": "bytes",
        "Content-Length": str(size if not wanted else end - start + 1),
        # A new build replaces this file under the same name at a new version, so
        # revalidate every time; the download itself is resumable, not cacheable.
        "Cache-Control": "no-cache",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": 'attachment; filename="%s"' % name,
    }
    if wanted:
        headers["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
    if request.method == "HEAD":
        return Response(status=206 if wanted else 200, headers=headers)

    def generate():
        remaining = end - start + 1
        with open(path, "rb") as handle:
            handle.seek(start)
            while remaining > 0:
                data = handle.read(min(256 * 1024, remaining))
                if not data:
                    return
                remaining -= len(data)
                yield data

    return Response(generate(), status=206 if wanted else 200, headers=headers)
