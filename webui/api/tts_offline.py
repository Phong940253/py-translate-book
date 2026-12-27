"""Offline audio packs over HTTP: manifest, per-chapter bytes, background build.

An offline pack is a re-encoded chapter (~24 kbps Opus, 10 MB per hour) that a
phone stores in its own cache; ``pytb.tts.offline`` builds them and this module
is the only place they are served. Two things are worth knowing:

* the manifest answers **estimated** sizes for chapters that are not built yet
  (bundle bytes x 0.21, measured), so the UI can show "N chapters, ~X MB" before
  spending an hour of server CPU;
* building a whole book takes ~25 s per 18 minutes of audio, so a book-wide
  request is a *background* job and the reader downloads chapters as they become
  ready. Single chapters are built on demand by ``GET chapter``.

Nothing here re-encodes an already-built pack, and a build never deletes what it
just wrote (see ``OfflinePacks.evict_lru``).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading

from flask import Blueprint, Response, jsonify, request

import webui.tts_audio as tts_audio
from pytb import tts
from pytb.tts import offline
import webui.reader as reader
from webui.services import _reader_doc_for

bp = Blueprint("tts_offline", __name__)

#: Measured on a 17.8 minute chapter: 2.98 MB pack for a 14.2 MB bundle.
#: Only used to answer "how big will this be" before the pack exists.
_SIZE_RATIO = 0.21
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


def _quality(value) -> int:
    try:
        kbps = int(value)
    except (TypeError, ValueError):
        return offline.QUALITY_DEFAULT
    return kbps if kbps in offline.QUALITIES else offline.QUALITY_DEFAULT


def _voice(value) -> str:
    return (value or "").strip()


def _chapters(doc) -> int:
    """How many readable chapters the EPUB has."""
    return len(getattr(doc, "chapters", ()) or ())


def _chapter_range(doc, args) -> tuple[int, int]:
    total = _chapters(doc)
    first = max(1, int(args.get("from") or 1))
    last = int(args.get("to") or total or 1)
    return first, max(first, min(last, total or 1))


def _chapter_info(doc, n: int, voice: str) -> dict | None:
    """The online chapter's timing, which is the only list of paragraph ranges."""
    return tts.ENGINE.chapter_audio(doc, n, voice=voice or None, fill=1)


def _pack_for(doc, book: str, voice: str, n: int, kbps: int) -> dict | None:
    """The chapter's up-to-date pack timing, built if needed; None if it can't be.

    A chapter whose online audio is gone cannot be checked, so an existing pack
    is served as it is. One with paragraphs missing was translated again and has
    no new audio yet: the old pack would read the old text.
    """
    info = _chapter_info(doc, n, voice)
    if not info:
        return offline.PACKS.meta(book, voice, n, kbps)
    if "missing" in info:
        return None
    return offline.PACKS.build(book, voice, n, kbps, info)


def _mimetype(path: str) -> str:
    return "audio/ogg" if path.endswith(".ogg") else "audio/mpeg"


def _serve_file(path: str) -> Response:
    """One pack, honouring ``Range`` (the reader seeks inside it)."""
    size = os.path.getsize(path)
    wanted = tts_audio.parse_range(request.headers.get("Range"), size)
    if wanted is False:
        return Response(status=416, headers={"Content-Range": "bytes */%d" % size,
                                             "Accept-Ranges": "bytes"})
    start, end = wanted if wanted else (0, size - 1)
    status = 206 if wanted else 200
    headers = {
        "Content-Type": _mimetype(path),
        "Accept-Ranges": "bytes",
        "Content-Length": str(size if not wanted else end - start + 1),
        # A pack is content-addressed by chapter/voice/quality, but re-rendering
        # a chapter changes the bundle under it — revalidate rather than cache.
        "Cache-Control": "private, no-cache",
        "X-Content-Type-Options": "nosniff",
    }
    if wanted:
        headers["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
    if request.method == "HEAD":
        return Response(status=status, headers=headers)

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

    return Response(generate(), status=status, headers=headers)


@bp.route("/api/tts/offline/manifest")
def api_tts_offline_manifest():
    """What can be downloaded: per chapter size, duration and readiness."""
    doc, err = _reader_doc_for(request.args.get("path", ""))
    if err:
        return err
    voice = _voice(request.args.get("voice"))
    kbps = _quality(request.args.get("q"))
    packs = offline.PACKS
    book = os.path.basename(getattr(doc, "path", "") or "")
    cached = tts.ENGINE.cached_chapters(doc, voice or None).get("chapters") or []
    bundles = {int(row["n"]): int(row.get("bytes") or 0) for row in cached}
    entries = []
    for n in range(1, _chapters(doc) + 1):
        doc_meta = packs.meta(book, voice, n, kbps)
        if doc_meta is not None:
            entries.append({"n": n, "ready": True, "bytes": int(doc_meta.get("bytes") or 0),
                            "total": float(doc_meta.get("total") or 0.0)})
            continue
        estimate = int(bundles.get(n, 0) * _SIZE_RATIO)
        entries.append({"n": n, "ready": False, "bytes": estimate, "total": 0.0,
                        "cached": n in bundles})
    return jsonify({
        "q": kbps,
        "ratio": _SIZE_RATIO,
        # The client shows "cả sách: N chương" before anything is built, so the
        # count has to be in the payload (it used to fall back to the reader's
        # own meta and silently printed nothing when that was empty).
        "total": len(entries),
        "chapters": entries,
        "bytes": sum(entry["bytes"] for entry in entries),
        "ready": sum(1 for entry in entries if entry["ready"]),
    })


@bp.route("/api/tts/offline/chapter")
def api_tts_offline_chapter():
    """One chapter's pack (built on demand) or its timing with ``?meta=1``."""
    doc, err = _reader_doc_for(request.args.get("path", ""))
    if err:
        return err
    try:
        n = int(request.args.get("n", "1"))
    except (TypeError, ValueError):
        return jsonify({"error": "n must be an integer"}), 400
    voice = _voice(request.args.get("voice"))
    kbps = _quality(request.args.get("q"))
    book = os.path.basename(getattr(doc, "path", "") or "")
    doc_meta = _pack_for(doc, book, voice, n, kbps)
    path = offline.PACKS.audio_path(book, voice, n, kbps)
    if doc_meta is None or path is None:
        return jsonify({"available": False, "reason": "not-cached"}), 409
    if request.args.get("meta"):
        return jsonify(_payload(doc_meta, n))
    return _serve_file(path)


def _payload(doc_meta: dict, n: int) -> dict:
    """The reader's timeline shape (seconds, ``exact``), from a pack's own JSON."""
    return {
        "available": True,
        "exact": True,
        "codec": doc_meta.get("codec") or "",
        "sr": doc_meta.get("sr") or 48000,
        "total": doc_meta.get("total") or 0.0,
        "bytes": doc_meta.get("bytes") or 0,
        "q": doc_meta.get("q") or offline.QUALITY_DEFAULT,
        "n": int(n),
        "items": doc_meta.get("items") or [],
    }


@bp.route("/api/tts/offline/packs")
def api_tts_offline_packs():
    """Packs already built for one book (server-side inventory)."""
    doc, err = _reader_doc_for(request.args.get("path", ""))
    if err:
        return err
    voice = _voice(request.args.get("voice"))
    kbps = _quality(request.args.get("q"))
    book = os.path.basename(getattr(doc, "path", "") or "")
    rows = []
    for n in range(1, _chapters(doc) + 1):
        doc_meta = offline.PACKS.meta(book, voice, n, kbps)
        if doc_meta is not None:
            rows.append({"n": n, "bytes": int(doc_meta.get("bytes") or 0),
                         "codec": doc_meta.get("codec") or "",
                         "total": float(doc_meta.get("total") or 0.0)})
    return jsonify({"chapters": rows, "bytes": sum(row["bytes"] for row in rows),
                    "total_bytes": offline.PACKS.total_bytes()})


@bp.route("/api/tts/offline/build", methods=["POST"])
def api_tts_offline_build():
    """Start building a chapter range in the background ("download whole book")."""
    body = request.get_json(silent=True) or {}
    doc, err = _reader_doc_for(body.get("path", ""))
    if err:
        return err
    voice = _voice(body.get("voice"))
    kbps = _quality(body.get("q"))
    first, last = _chapter_range(doc, body)
    book = os.path.basename(getattr(doc, "path", "") or "")
    key = "%s|%s|%d" % (book, voice, kbps)
    with _JOBS_LOCK:
        running = _JOBS.get(key)
        if running and running.get("state") == "running":
            return jsonify(_public_job(running)), 202
        job = {"state": "running", "done": 0, "total": last - first + 1,
               "path": getattr(doc, "path", ""),
               "bytes": 0, "error": "", "stop": False, "from": first, "to": last,
               "chapter": first, "voice": voice, "q": kbps, "book": book}
        _JOBS[key] = job
    thread = threading.Thread(target=_build_loop, args=(key, job), daemon=True,
                              name="tts-offline-build")
    thread.start()
    return jsonify(_public_job(job)), 202


@bp.route("/api/tts/offline/build/stop", methods=["POST"])
def api_tts_offline_build_stop():
    """Ask a running build to stop after the chapter in flight."""
    body = request.get_json(silent=True) or {}
    # Same key as the build itself, which goes by file name.
    key = "%s|%s|%d" % (os.path.basename(body.get("path") or ""), _voice(body.get("voice")),
                        _quality(body.get("q")))
    with _JOBS_LOCK:
        job = _JOBS.get(key)
        if job is None:
            return jsonify({"error": "no such build"}), 404
        job["stop"] = True
    return jsonify(_public_job(job))


@bp.route("/api/tts/offline/status")
def api_tts_offline_status():
    """Progress of the build for this book (cheap; polled while downloading)."""
    path = request.args.get("path", "")
    key = "%s|%s|%d" % (os.path.basename(path or ""), _voice(request.args.get("voice")),
                        _quality(request.args.get("q")))
    with _JOBS_LOCK:
        job = _JOBS.get(key)
        if job is None:
            return jsonify({"state": "idle", "done": 0, "total": 0, "bytes": 0,
                            "error": ""})
        return jsonify(_public_job(job))


def _public_job(job: dict) -> dict:
    """The job fields that are safe to hand back (no stop flag, no live doc)."""
    return {"state": job["state"], "done": job["done"], "total": job["total"],
            "bytes": job["bytes"], "error": job["error"], "chapter": job["chapter"],
            "q": job["q"]}


def _build_loop(key: str, job: dict) -> None:
    """Build the requested chapters, one at a time, updating the job as it goes.

    Sequential on purpose: an ffmpeg Opus encode already saturates a core and
    the server is usually rendering something else at the same time. Two books
    can still build in parallel because each one has its own job and thread.
    """
    try:
        _build_chapters(job)
    finally:
        # Whatever ended the thread, the job must not stay "running": that
        # refuses every later build of this book until the server restarts.
        with _JOBS_LOCK:
            if job["state"] == "running":
                job["state"] = "error"
                job["error"] = job["error"] or "build failed, see the server log"


def _build_chapters(job: dict) -> None:
    """The chapter loop of ``_build_loop``."""
    try:
        doc = reader.load_book(job["path"])
    except (OSError, ValueError) as exc:
        with _JOBS_LOCK:
            job["state"], job["error"] = "error", str(exc)
        return
    for n in range(job["from"], job["to"] + 1):
        with _JOBS_LOCK:
            if job["stop"]:
                job["state"] = "stopped"
                return
            job["chapter"] = n
        try:
            doc_meta = _pack_for(doc, job["book"], job["voice"], n, job["q"])
        except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error) as exc:
            doc_meta = None
            with _JOBS_LOCK:
                job["error"] = "chapter %d: %s" % (n, exc)
        with _JOBS_LOCK:
            job["done"] += 1
            if doc_meta:
                job["bytes"] += int(doc_meta.get("bytes") or 0)
    with _JOBS_LOCK:
        job["state"] = "done"


@bp.route("/api/tts/offline/clear", methods=["POST"])
def api_tts_offline_clear():
    """Delete built packs: one book, or every pack on the server."""
    body = request.get_json(silent=True) or {}
    book = (body.get("path") or "").strip()
    voice = _voice(body.get("voice"))
    if not book:
        files = freed = 0
        for path, size, _mtime in offline.PACKS.inventory():
            try:
                os.remove(path)
                os.remove(os.path.splitext(path)[0] + ".json")
            except OSError:
                continue
            files += 1
            freed += size
        return jsonify({"files": files, "bytes": freed})
    doc, err = _reader_doc_for(book)
    if err:
        return err
    name = os.path.basename(getattr(doc, "path", "") or "")
    files = freed = 0
    for path, size, _mtime in offline.PACKS.inventory():
        try:
            with open(os.path.splitext(path)[0] + ".json", encoding="utf-8") as fh:
                doc_meta = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(doc_meta, dict):
            continue
        if doc_meta.get("book") != name or (voice and doc_meta.get("voice") != voice):
            continue
        try:
            os.remove(path)
            os.remove(os.path.splitext(path)[0] + ".json")
        except OSError:
            continue
        files += 1
        freed += size
    return jsonify({"files": files, "bytes": freed})
