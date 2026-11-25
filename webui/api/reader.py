"""reader API routes."""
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
import webui.reader as reader
import webui.library_db as library_db
import webui.lookup as lookup
import webui.i18n as i18n
import webui.tts_audio as tts_audio

from pytb.job import (
    list_supported_engines,
    list_engine_models,
)
from pytb.model_lister import fetch_models

from flask import Blueprint
from webui import runtime

bp = Blueprint('reader', __name__)
from webui.services import _doc_error_page, _reader_doc, _reader_doc_for, _reader_path, _validate_epub_path


@bp.route("/api/reader/meta")
def api_reader_meta():
    doc, err = _reader_doc()
    if err:
        return err
    return jsonify(doc.meta())

@bp.route("/api/reader/image")
def api_reader_image():
    doc, err = _reader_doc()
    if err:
        return err
    src = request.args.get("src", "")
    data, mime = reader.read_image(doc.path, src)
    if not data:
        abort(404)
    return send_file(io.BytesIO(data), mimetype=mime, max_age=86400)

@bp.route("/api/reader/toc")
def api_reader_toc():
    """Nested TOC (EPUB3 nav / EPUB2 ncx) + landmarks + page-list."""
    doc, err = _reader_doc()
    if err:
        return err
    return jsonify(doc.toc_payload())

@bp.route("/api/reader/doc")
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
    tts.ENGINE.note_chapter(doc.path, n)   # same write-through context
    return Response(
        page,
        mimetype="text/html",
        headers={
            "Content-Security-Policy": reader.CHAPTER_CSP,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )

@bp.route("/api/reader/res")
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

@bp.route("/api/reader/state", methods=["GET", "PUT"])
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

@bp.route("/api/reader/search")
def api_reader_search():
    """Full-book text search (plain scan over the spine, cached per book)."""
    doc, err = _reader_doc()
    if err:
        return err
    q = request.args.get("q", "")
    try:
        # No `max`/`per` means "give me the whole book": the reader used to cap
        # at 200 hits and 8 per chapter, which hid real occurrences behind
        # "(đã giới hạn)".
        max_hits = int(request.args.get("max", "0"))     # 0 = no cap
        per_chapter = int(request.args.get("per", "8"))  # snippets per chapter
    except (TypeError, ValueError):
        return jsonify({"error": "max/per must be integers"}), 400
    try:
        return jsonify(
            reader.search_book(doc, q, max_hits=max_hits, per_chapter=per_chapter)
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

@bp.route("/api/reader/annotations", methods=["GET", "POST", "PUT", "DELETE"])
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

@bp.route("/api/reader/lookup", methods=["POST"])
def api_reader_lookup():
    payload = request.get_json(silent=True) or {}
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "text is required"}), 400
    ctx = payload.get("ctx")
    try:
        return jsonify(lookup.explain(
            runtime.get("load_config")(),
            text.strip()[: lookup.MAX_TEXT],
            ctx.strip()[: lookup.MAX_CTX] if isinstance(ctx, str) else "",
            # Answers are cached, so asking again is free — unless the reader
            # wants a fresh one ("Tra lại").
            refresh=bool(payload.get("refresh")),
        ))
    except lookup.LookupError as e:
        return jsonify({"error": str(e)}), 502

@bp.route("/api/tts/voices")
def api_tts_voices():
    tts.ENGINE.ensure_warm()
    return jsonify(tts.ENGINE.status())

@bp.route("/api/tts", methods=["POST"])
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
    tts.ENGINE.ensure_warm()
    try:
        wav, segs = tts.ENGINE.synthesize(text, voice)
    except RuntimeError as e:
        return jsonify({"error": str(e), "state": tts.ENGINE.state}), 503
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

@bp.route("/api/tts/stream", methods=["POST"])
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
    # Wait for a cold start instead of refusing: the client is a phone whose
    # only feedback would otherwise be a button that does nothing.
    tts.ENGINE.wait_until_ready()
    try:
        gen = tts.ENGINE.synthesize_stream(text, voice)
        first = next(gen)  # surface engine errors BEFORE the 200 headers
    except StopIteration:
        return jsonify({"error": "empty text"}), 400
    except RuntimeError as e:
        return jsonify({"error": str(e), "state": tts.ENGINE.state}), 503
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

_CACHE_CHAPTERS_MAX = 999

_CACHE_WORKERS_MAX = 4        # pre-render engine instances (0 = auto)

# A chapter that is a few paragraphs short of its bundle renders those first
# (~0.5 s each) instead of falling back: the fallback takes seconds per chapter
# anyway and never survives the screen going off.
_CHAPTER_FILL_MAX = 12

@bp.route("/api/tts/chapter-audio")
def api_tts_chapter_audio():
    """A whole cached chapter as one seekable MP3 (see ``webui.tts_audio``).

    ``?meta=1`` answers the paragraph timing instead of the audio, so the
    reader can map ``currentTime`` back to a paragraph for the highlight.
    ``?from=<item>`` starts the virtual file at that document item ("read from
    here"), which is a different file rather than a client-side seek.
    A chapter that is not fully pre-rendered answers 409 — the reader then keeps
    the sentence-by-sentence stream, which needs no cache.
    """
    doc, err = _reader_doc()
    if err:
        return err
    try:
        n = int(request.args.get("n", "1"))
        start_index = int(request.args.get("from", "0") or 0)
    except (TypeError, ValueError):
        return jsonify({"error": "n and from must be integers"}), 400
    if start_index < 0:
        start_index = 0
    voice = request.args.get("voice") or None
    try:
        info = tts.ENGINE.chapter_audio(doc, n, voice, fill=_CHAPTER_FILL_MAX)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if info is None:
        return jsonify({"available": False, "reason": "not-cached"}), 409
    if "missing" in info:
        return jsonify({"available": False, "reason": "partial",
                        "missing": info["missing"][:20]}), 409
    if request.args.get("meta"):
        return jsonify(tts_audio.meta_payload(info, start_index))
    return tts_audio.media_response(info, start_index)

@bp.route("/api/tts/cache/status")
def api_tts_cache_status():
    """Current/last pre-render job + total cache size (cheap; polled)."""
    return jsonify(tts.ENGINE.cache_status())

@bp.route("/api/tts/cache/inspect")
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
        data = tts.ENGINE.inspect_cache(doc, ch, voice)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    data.update(tts.ENGINE.cache_status())
    return jsonify(data)

@bp.route("/api/tts/cache/chapters")
def api_tts_cache_chapters():
    """List cached chapter bundles for the selected book and voice."""
    doc, err = _reader_doc()
    if err:
        return err
    try:
        data = tts.ENGINE.cached_chapters(doc, request.args.get("voice"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    data.update(tts.ENGINE.cache_status())
    return jsonify(data)

@bp.route("/api/tts/cache/delete", methods=["POST"])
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
        data = tts.ENGINE.delete_cached_chapter(doc, ch, voice)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    data.update(tts.ENGINE.cache_status())
    return jsonify(data)

@bp.route("/api/tts/cache/delete-range", methods=["POST"])
def api_tts_cache_delete_range():
    """Drop every cached chapter of a book inside an inclusive range.

    The reader panel offers this after a range of chapters was translated
    again: their audio was rendered from the old text, so it has to go before
    a pre-render can replace it. Like the single-chapter delete, it touches no
    EPUB, checkpoint or job record.
    """
    payload = request.get_json(silent=True) or {}
    doc, err = _reader_doc_for(payload.get("path", ""))
    if err:
        return err
    try:
        ch_from = int(payload.get("from", 0))
        ch_to = int(payload.get("to", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "from and to must be integers"}), 400
    voice = payload.get("voice")
    if voice is not None and not isinstance(voice, str):
        return jsonify({"error": "voice must be a string"}), 400
    try:
        data = tts.ENGINE.delete_cached_chapters(doc, ch_from, ch_to, voice)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    data.update(tts.ENGINE.cache_status())
    return jsonify(data)


@bp.route("/api/tts/cache/start", methods=["POST"])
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
    tts.ENGINE.ensure_warm()
    try:
        job = tts.ENGINE.start_cache(doc, voice, ch, chapters,
                                        book=os.path.basename(doc.path),
                                        workers=workers)
    except RuntimeError as e:
        return jsonify({"error": str(e), "state": tts.ENGINE.state}), 503
    except ValueError as e:
        return jsonify({"error": str(e)}), 409
    return jsonify({"job": job})

@bp.route("/api/tts/cache/stop", methods=["POST"])
def api_tts_cache_stop():
    return jsonify(tts.ENGINE.stop_cache())

@bp.route("/api/tts/cache/clear", methods=["POST"])
def api_tts_cache_clear():
    try:
        return jsonify(tts.ENGINE.clear_cache())
    except ValueError as e:
        return jsonify({"error": str(e)}), 409
