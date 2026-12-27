"""jobs API routes."""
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

from pytb.job import (
    list_supported_engines,
    list_engine_models,
)
from pytb.checkpoint import done_ranges, merge_ranges
from pytb.model_lister import fetch_models

from flask import Blueprint

bp = Blueprint('jobs', __name__)
from webui.safepaths import _job_paths_error
from webui.services import _chapter_range_error, whole_number
from webui.services import _as_bool, _as_int, _as_optional_positive_int, _job_meta, _job_payload, _live_job, _precache_range_error, _takeover_stale_run
from webui import runtime


@bp.route("/api/jobs/<job_id>/rules")
def api_job_rules(job_id):
    """Return the global cross-chapter rules for a job (JSON)."""
    job = runtime.registry().get(job_id)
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
        from pytb.global_rules import GlobalRulesManager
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

@bp.get("/api/jobs")
def api_jobs():
    jobs = []
    for job in runtime.registry().all():
        meta = _job_meta(job.id) or job.meta()
        jobs.append(_job_payload(meta, full=False))
    return jsonify({"jobs": jobs})

@bp.post("/api/jobs")
def api_job_create():
    payload = request.get_json(silent=True) or {}
    engine = str(payload.get("engine") or "").strip()
    input_path = str(payload.get("input") or "").strip()
    if not engine or not input_path:
        return jsonify({"error": "engine and input are required"}), 400

    cfg = runtime.get("load_config")()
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
        "config_path": str(payload.get("config_path") or "").strip() or runtime.default_config_path(),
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
    error = (_job_paths_error(params) or _chapter_range_error(params)
             or _precache_range_error(params))
    if error:
        return jsonify({"error": error}), 400
    job = runtime.registry().create(params)
    runtime.get("core_runner").start_job(runtime.registry(), job)
    meta = _job_meta(job.id) or job.meta()
    return jsonify({"job": _job_payload(meta)}), 201

@bp.get("/api/jobs/<job_id>")
def api_job(job_id: str):
    meta = _job_meta(job_id)
    if not meta:
        return jsonify({"error": "job not found"}), 404
    return jsonify({"job": _job_payload(meta)})

@bp.get("/api/jobs/<job_id>/state")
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

def _translated_ranges(params: dict, progress: dict) -> tuple[int, list[list[int]]]:
    """``(last completed chapter, [[first, last], ...])`` of a job's output.

    The checkpoint outlives the job record, so it decides when it exists. The
    record alone only vouches for this run, which starts at ``from_chapter``:
    the chapters before it are still the source text.
    """
    last = whole_number(progress.get("last_completed"))
    output = str(params.get("output") or "")
    checkpoint = book_store._read_checkpoint(output + ".checkpoint.json") if output else None
    if checkpoint:
        last = max(last, whole_number(checkpoint.get("last_completed_chapter")))
        return last, done_ranges(checkpoint)
    first = max(1, whole_number(params.get("from_chapter")))
    return last, merge_ranges([[first, last]])


@bp.get("/api/jobs/<job_id>/chapters")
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

    last_completed, translated = _translated_ranges(params, progress)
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
    disk = getattr(tts.ENGINE, "disk", None)
    try:
        # The engine only learns its default voice once the model is loaded, so
        # an early page load falls back to the job's own voice and then to the
        # preferred one -- the same key the pre-render wrote its bundles under.
        voice = tts.ENGINE.resolve_voice(params.get("tts_voice") or None)
        if not voice:
            voice = params.get("tts_voice") or getattr(reader, "_PREFERRED_VOICE", None)
        if disk is not None and chapters:
            row_book = os.path.basename(output or book_path or "")
            for row in disk.cached_chapters(row_book, voice):
                audio[int(row["n"])] = row
    except Exception:  # noqa: BLE001 - the audio column is optional
        audio = {}

    total = len(chapters) or int(progress.get("total_chapters") or 0)
    # Which chapters have a per-chapter log file (only jobs run since chaplog
    # landed have them; an older job has none and every row says so).
    logged = set(runtime.registry().chapters_with_log(job_id))
    rows = [
        {
            "n": item["n"],
            "title": item["title"],
            "chars": item["chars"],
            "translated": any(first <= item["n"] <= last for first, last in translated),
            "has_log": item["n"] in logged,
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

@bp.get("/api/jobs/<job_id>/chapters/<int:n>/log")
def api_job_chapter_log(job_id: str, n: int):
    """One chapter's own log: ``<job_dir>/<id>.ch/<nnnn>.log``.

    A chapter without a log is a normal answer, not an error: the job log is
    capped to its newest lines, and jobs from before chaplog existed have no
    per-chapter files at all, so the page has to say "no log" rather than show
    a red failure toast.

    ``?part=io`` returns the sibling ``<nnnn>.io.log`` instead: the model's
    prompt and answer for that chapter, which is what someone reopening a bad
    chapter reads to judge the model.
    """
    if not _job_meta(job_id):
        return jsonify({"error": "job not found"}), 404
    part = (request.args.get("part") or "log").strip().lower()
    if part not in ("log", "io"):
        return jsonify({"error": "part must be 'log' or 'io'"}), 400
    if part == "io":
        text = runtime.registry().read_chapter_io(job_id, n)
    else:
        text = runtime.registry().read_chapter_log(job_id, n)
    return jsonify({
        "job": job_id,
        "chapter": n,
        "part": part,
        "present": text is not None,
        "lines": len(text.splitlines()) if text else 0,
        "chars": len(text) if text else 0,
        "text": text or "",
    })

@bp.patch("/api/jobs/<job_id>")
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
        if engine not in list_supported_engines(runtime.get("load_config")()):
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
    error = (_job_paths_error(params) or _chapter_range_error(params)
             or _precache_range_error(params))
    if error:
        return jsonify({"error": error}), 400
    if not params.get("output"):
        return jsonify({"error": "output is required"}), 400
    job.params = params
    job.stop_requested = False
    runtime.registry().save(job)
    meta = _job_meta(job_id) or job.meta()
    return jsonify({"job": _job_payload(meta)})

@bp.post("/api/jobs/<job_id>/stop")
def api_job_stop(job_id: str):
    job = _live_job(job_id)
    if not job:
        return jsonify({"error": "job not found"}), 404
    runtime.registry().request_stop(job)
    proc = runtime.get("core_runner").request_hard_stop(job_id)
    if proc is not None:
        proc.join(timeout=2)
        runtime.get("core_runner")._PROCS.pop(job_id, None)
        # The worker kept its progress in the JSON; this process's copy is from
        # the launch, and saving it as it is would wipe that progress.
        runtime.registry().reload(job_id)
        if job.status in ("running", "queued"):
            job.status = "stopped"
            job.stop_requested = True
            runtime.registry().save(job)
    meta = _job_meta(job_id) or job.meta()
    return jsonify({"job": _job_payload(meta)})

@bp.delete("/api/jobs/<job_id>")
def api_job_delete(job_id: str):
    """Forget one job (record + log). Output EPUB/checkpoint are kept."""
    job = _live_job(job_id)
    meta = _job_meta(job_id)
    if job is None and not meta:
        return jsonify({"error": "job not found"}), 404
    status = job.status if job is not None else (meta or {}).get("status")
    if status in ("running", "queued"):
        return jsonify({"error": f"cannot delete a {status} job, stop it first"}), 409
    if not runtime.registry().delete(job_id):
        return jsonify({"error": "job not found"}), 404
    return jsonify({"deleted": job_id})

#: A run in one of these states has ended and may be continued.
_RESUMABLE = ("stopped", "interrupted", "error")

#: How long Resume waits for the previous worker to finish exiting.
_WORKER_EXIT_SECS = 5.0


@bp.post("/api/jobs/<job_id>/resume")
def api_job_resume(job_id: str):
    job = _live_job(job_id)
    if not job:
        return jsonify({"error": "job not found"}), 404
    # A record left at "running" by a worker that no longer exists is a dead
    # run, not a live one: take it over instead of refusing to resume.
    _takeover_stale_run(job)
    if job.status not in _RESUMABLE:
        return _resume_refused(job, job.status)
    # The status alone cannot decide: two quick clicks, or two servers sharing
    # the folder, both read "stopped" and both started a worker on one output.
    if not _claim_finished_run(job_id):
        return _resume_refused(job, "running")
    try:
        # Another run may have started and ended between the check and the claim.
        job = _live_job(job_id)
        if job is None or job.status not in _RESUMABLE:
            runtime.registry().release_run(job_id)
            if job is None:
                return jsonify({"error": "job not found"}), 404
            return _resume_refused(job, job.status)
        _restart(job)
    except BaseException:
        runtime.registry().release_run(job_id)
        raise
    meta = _job_meta(job_id) or job.meta()
    return jsonify({"job": _job_payload(meta)})


def _claim_finished_run(job_id: str) -> bool:
    """Claim a job that reads as ended, waiting briefly for its worker to exit.

    A worker saves "stopped" a moment before it is gone, and Stop followed by
    Resume is a normal thing to click. The wait ends as soon as the job runs
    again, i.e. when another request won the claim.
    """
    deadline = time.monotonic() + _WORKER_EXIT_SECS
    while not runtime.registry().claim_run(job_id):
        job = _live_job(job_id)
        if job is None or job.status not in _RESUMABLE or time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _resume_refused(job, status: str):
    """409 with the live state, so a page holding a stale "stopped" snapshot can
    refresh itself instead of retrying forever."""
    meta = _job_meta(job.id) or job.meta()
    return jsonify({
        "error": f"cannot resume a {status} job",
        "job": _job_payload(meta),
    }), 409


def _restart(job) -> None:
    """Start a worker for a finished run (the caller holds the run claim)."""
    job_id = job.id
    before = job.status
    job.stop_requested = False
    runtime.registry().clear_stop_request(job_id)
    job.error = None
    job.result = None
    job.progress = {}
    job.events = []
    params = dict(job.params)
    params["reset_checkpoint"] = False
    params["disable_resume"] = False
    job.params = params
    job.status = "running"
    runtime.registry().save(job)
    try:
        runtime.get("core_runner").start_job(runtime.registry(), job)
    except BaseException:
        # Nothing is running: leave the record resumable, not stuck at "running".
        job.status = before
        runtime.registry().save(job)
        raise


@bp.route("/api/jobs/<job_id>/stream")
def api_job_stream(job_id):
    job = runtime.registry().get(job_id)
    if not job:
        abort(404)

    log_path = runtime.registry()._log_path(job_id)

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
            meta = runtime.registry().load_meta(job_id) or {}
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
