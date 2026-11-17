"""Runs a translation job in a background worker and forwards logs/events.

The worker runs ``translator.job.run_translation`` (the same code path as the
CLI) with a ``progress_cb`` that updates the Job in the registry. A logging
handler captures root-logger records into the job's log buffer so the web UI can
tail ``translation.log`` without file-watching.

The worker runs in a ``threading.Thread`` by default, or a
``multiprocessing.Process`` when ``PYTB_JOB_PROCESS != "0"``. A Process isolates
a hung/slow engine from the web server and lets Stop call ``terminate()`` for an
instant kill. Because Windows uses ``spawn`` (separate memory per process), the
subprocess worker re-opens the registry from disk and shares state via the job's
JSON / ``.log`` files rather than in-memory objects.
"""

import atexit
import logging
import multiprocessing
import os
import queue
import threading
import time

from translator.job import run_translation, read_config
from translator.translator import _TranslationStopped


# Default to a subprocess worker (instant kill via terminate()); set
# PYTB_JOB_PROCESS=0 to fall back to an in-process thread (e.g. for tests that
# monkeypatch build_engine in the parent process).
_USE_PROCESS = os.environ.get("PYTB_JOB_PROCESS", "1") != "0"

# job_id -> multiprocessing.Process (only populated in process mode).
_PROCS: dict[str, "multiprocessing.Process"] = {}
# job_id -> threading.Thread (only populated in thread mode).
_THREADS: dict[str, threading.Thread] = {}


def job_is_alive(job_id: str) -> bool:
    """True when a worker this process started still owns the job.

    Used by the endpoints that act on a job's status (resume/stop/delete): a
    subprocess worker writes the job JSON itself, so the cached Job object can
    still say "running" long after the worker failed, and a stale "running"
    status used to block a legitimate resume with 409.
    """
    p = _PROCS.get(job_id)
    if p is not None and p.is_alive():
        return True
    t = _THREADS.get(job_id)
    return t is not None and t.is_alive()


def _pre_render_tts_chapter_cache(output_path: str, chapter: int, should_stop,
                                  voice=None) -> None:
    """Render one completed translation chapter into the shared TTS cache."""
    from webui import reader

    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    reader.ENGINE.enable_disk(os.path.join(project_root, "cache", "tts"))
    doc = reader.load_book(output_path)
    reader.ENGINE.ensure_warm()
    while reader.ENGINE.state not in ("ready", "error"):
        if should_stop():
            raise _StopRequested()
        time.sleep(0.25)
    if reader.ENGINE.state == "error":
        raise RuntimeError(reader.ENGINE.error or "TTS engine failed to load")

    cache_job = reader.ENGINE.start_cache(
        doc,
        voice=voice,
        ch_from=chapter,
        chapters=1,
        book=os.path.basename(output_path),
    )
    while cache_job.get("state") == "running":
        if should_stop():
            reader.ENGINE.stop_cache()
            raise _StopRequested()
        time.sleep(0.5)
        cache_job = reader.ENGINE.cache_status().get("job") or {}
    if cache_job.get("state") == "error":
        raise RuntimeError(cache_job.get("error") or "TTS disk cache generation failed")


def _run_tts_cache_worker(output_path: str, chapters: queue.Queue, should_stop,
                          log, voice=None) -> None:
    """Consume completed chapters sequentially without blocking translation."""
    while True:
        chapter = chapters.get()
        try:
            if chapter is None:
                return
            if should_stop():
                from webui import reader
                reader.ENGINE.stop_cache()
                continue
            try:
                _pre_render_tts_chapter_cache(
                    output_path, chapter, should_stop, voice=voice
                )
            except _StopRequested:
                from webui import reader
                reader.ENGINE.stop_cache()
                continue
            except Exception as exc:  # noqa: BLE001
                log(f"TTS cache chapter {chapter} failed: {exc}")
        finally:
            chapters.task_done()


class _StopRequested(Exception):
    pass


class JobLogHandler(logging.Handler):
    def __init__(self, job, registry):
        super().__init__()
        self.job = job
        self.registry = registry
        self.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
        )

    def emit(self, record):
        try:
            self.registry.append_log(self.job, self.format(record))
        except Exception:  # noqa: BLE001
            pass


def _run(registry, job, params, engine=None, should_stop=None):
    """Worker body. Runs in-process (thread path) or is wrapped by ``_run_proc``
    (subprocess path). ``should_stop`` is consulted cooperatively so a job can
    finish the current chapter cleanly before aborting."""
    should_stop = should_stop or (lambda: job.stop_requested)
    job.status = "running"
    registry.save(job)

    handler = JobLogHandler(job, registry)
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        params = dict(params)
        config_path = params.pop("config_path", None)
        tts_disk_cache = bool(params.pop("tts_disk_cache", False))
        tts_voice = params.pop("tts_voice", None)
        config = read_config(config_path) if config_path else {}
        cache_queue = queue.Queue()
        cache_thread = None
        if tts_disk_cache:
            cache_thread = threading.Thread(
                target=_run_tts_cache_worker,
                args=(
                    params["output"],
                    cache_queue,
                    should_stop,
                    lambda message: registry.append_log(job, message),
                    tts_voice,
                ),
                name=f"tts-cache-{job.id}",
                daemon=True,
            )
            cache_thread.start()

        def cb(event, data):
            if should_stop():
                raise _StopRequested()
            if event == "chapter_done" and tts_disk_cache:
                chapter = int(data.get("chapter_number") or 0)
                if chapter < 1:
                    raise ValueError("chapter_done event has no valid chapter number")
                cache_queue.put(chapter)
            registry.record_event(job, event, data)

        stats = run_translation(
            config,
            progress_cb=cb,
            should_stop=should_stop,
            engine_obj=engine,
            **params,
        )
        job.result = stats
        job.status = "stopped" if should_stop() else "done"
    except (_StopRequested, _TranslationStopped):
        job.status = "stopped"
    except Exception as exc:  # noqa: BLE001
        job.error = str(exc)
        job.status = "error"
    finally:
        if tts_disk_cache:
            cache_queue.put(None)
            cache_queue.join()
            if cache_thread is not None:
                cache_thread.join()
        root.removeHandler(handler)
        registry.save(job)


def _run_proc(job_dir: str, job_id: str, params: dict, engine=None):
    """Subprocess entry point. Re-opens the registry from disk (it cannot share
    the parent's in-memory objects under spawn) and reads the cooperative stop
    flag from the persisted JSON, since ``job.stop_requested`` is not shared
    across processes."""
    from webui.jobs import JobRegistry

    registry = JobRegistry(job_dir, relabel_stale=False)
    job = registry.get(job_id)
    if job is None:
        return
    _run(
        registry,
        job,
        params,
        engine,
        should_stop=lambda: bool(
            (registry.load_meta(job_id) or {}).get("stop_requested")
        ),
    )


def start_job(registry, job, engine=None):
    """Start a translation job. Returns the worker (Thread or Process)."""
    if _USE_PROCESS:
        p = multiprocessing.Process(
            target=_run_proc,
            args=(registry.job_dir, job.id, dict(job.params), engine),
            daemon=True,
        )
        p.start()
        _PROCS[job.id] = p
        return p
    t = threading.Thread(
        target=_run,
        args=(registry, job, dict(job.params), engine),
        daemon=True,
    )
    _THREADS[job.id] = t
    t.start()
    return t


def request_hard_stop(job_id: str):
    """Force-kill a running subprocess worker (no-op in thread mode)."""
    p = _PROCS.get(job_id)
    if p is not None and p.is_alive():
        p.terminate()
    return p


@atexit.register
def _cleanup_procs():
    for p in _PROCS.values():
        try:
            if p.is_alive():
                p.terminate()
        except Exception:  # noqa: BLE001
            pass
