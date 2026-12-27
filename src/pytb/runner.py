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
import multiprocessing.connection
import os
import threading
import time

from . import paths, tts
from .chaplog import ChapterLog
from .logging_utils import set_text_sink
from .job import run_translation, read_config
from .runclaim import process_started
from .translator import _TranslationStopped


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


# Engine instances the live pre-render keeps warm. Fixed on purpose: the
# queue is fed chapter by chapter, so the pool must not scale up and down
# (each extra instance costs ~9 s of load).
PRERENDER_WORKERS = 3
# How often the pre-render writes "engine N is on chapter X" to the job log. The
# pool lives in the worker process, so the log is the only place the user can
# see which chapter its engines are on.
PRERENDER_LOG_SECS = 15.0


class TtsPreRender:
    """Pre-render the TTS disk cache *while* the translation job runs.

    One follow job (``TTSCacheJob(follow=True)``) owns a fixed pool of engine
    instances and a queue of paragraphs: the translator publishes a chapter as
    soon as it is written, ``TTSCacheJob`` picks the chapter up on its next
    scan and its idle engines immediately start rendering it. Because the scan
    stops at the first untranslated chapter, the pre-render never runs ahead of
    the translation; because every engine pulls from the same queue, an engine
    is never parked on "its" chapter while another finished chapter waits.

    Restarting or resuming the job re-creates the pool: chapters already in the
    disk cache are skipped, so it continues with the queue that was left.
    """

    def __init__(self, output_path: str, should_stop, log, voice=None,
                 workers: int | None = None, ch_from: int | None = None,
                 ch_to: int | None = None):
        self.output_path = output_path
        self.should_stop = should_stop
        self.log = log
        self.voice = voice
        self.workers = int(workers or 0) or PRERENDER_WORKERS
        # Allowed pre-cache window (job option). Empty bounds mean "the whole
        # book", which is what follow mode always did.
        self.ch_from = _as_chapter(ch_from)
        self.ch_to = _as_chapter(ch_to)
        self.finished = threading.Event()
        self._thread = None
        self._job = None
        self._last_lines = ""
        self._last_lines_at = 0.0

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name="tts-prerender", daemon=True)
        self._thread.start()

    def signal_finished(self) -> None:
        """Tell the pool the translation is over — no more chapters arrive."""
        self.finished.set()

    def stop(self) -> None:
        """Release the pool: after the queue is drained, or right now.

        ``signal_finished()`` means the translation succeeded, so the chapters
        still queued are rendered first; a stop request ends that at once.
        Without the signal (error, stop) the pool is cancelled immediately.
        """
        thread = self._thread
        if self.finished.is_set() and thread is not None and thread.is_alive():
            self.log("Translation finished; the job stays open while the TTS "
                     "pre-render works through the chapters still queued")
            while thread.is_alive() and not self.should_stop():
                thread.join(timeout=1.0)
        self.finished.set()
        self.request_stop()
        if thread is not None and thread.is_alive():
            thread.join(timeout=30)

    def request_stop(self) -> None:
        try:
            tts.ENGINE.stop_cache()
        except Exception:  # noqa: BLE001 — stopping must never mask the result
            pass

    def _wait_engine(self) -> bool:
        tts.ENGINE.enable_disk(paths.TTS_CACHE_DIR)
        tts.ENGINE.ensure_warm()
        deadline = time.time() + 900
        while tts.ENGINE.state not in ("ready", "error"):
            if self.should_stop() or time.time() > deadline:
                return False
            time.sleep(0.25)
        return tts.ENGINE.state == "ready"

    def _load_doc(self):
        """Open the translation output, which the job writes chapter by chapter."""
        from webui import reader

        deadline = time.time() + 300
        while time.time() < deadline:
            if self.should_stop():
                return None
            try:
                return reader.load_book(self.output_path)
            except (OSError, ValueError, KeyError):
                # The EPUB is not on disk yet (or is mid-rewrite): retry.
                time.sleep(1.0)
        return None

    def _run(self) -> None:
        from webui import reader

        try:
            if not self._wait_engine():
                if tts.ENGINE.state == "error":
                    self.log(f"TTS pre-render skipped: {tts.ENGINE.error}")
                return
            doc = self._load_doc()
            if doc is None:
                self.log("TTS pre-render skipped: no translation output yet")
                return
            total = len(getattr(doc, "chapters", []) or [])
            ch_from = self.ch_from or 1
            ch_to = min(self.ch_to or total, total)
            if ch_to < ch_from:
                self.log(f"TTS pre-render skipped: chapter range "
                         f"{ch_from}-{ch_to} is empty ({total} chapters in the book)")
                return
            self.log(f"TTS pre-render: {self.workers} engines over chapters "
                     f"{ch_from}-{ch_to} of {total}, following the translation")
            self._job = tts.ENGINE.start_cache(
                doc,
                voice=self.voice,
                ch_from=ch_from,
                chapters=ch_to - ch_from + 1,
                book=os.path.basename(self.output_path),
                workers=self.workers,
                follow=True,
                is_finished=self.finished.is_set,
                loader=reader.load_book,
            )
            while True:
                status = tts.ENGINE.cache_status().get("job") or {}
                if status.get("state") != "running":
                    break
                if self.should_stop():
                    self.request_stop()
                self._report_engines(status)
                time.sleep(1.0)
            self._report()
        except Exception as exc:  # noqa: BLE001 — never fail the translation job
            self.log(f"TTS pre-render failed: {exc}")

    @staticmethod
    def _engine_lines(status: dict) -> str:
        """One line per engine: which chapter/paragraph it is rendering."""
        active = {int(item.get("slot") or 0): item
                  for item in (status.get("active") or [])}
        workers = int(status.get("workers") or 0)
        parts = []
        for slot in range(1, max(workers, max(active, default=0)) + 1):
            item = active.get(slot)
            if not item:
                parts.append(f"{slot}) idle")
                continue
            piece = item.get("piece") or 0
            pieces = item.get("pieces") or 0
            where = f"ch {item.get('ch')}"
            if piece and pieces:
                where += f" ¶ {piece}/{pieces}"
            parts.append(f"{slot}) {where}")
        return "TTS pre-render engines: " + ", ".join(parts)

    def _report_engines(self, status: dict) -> None:
        """Log what each engine is rendering, on change (throttled by time).

        The pool runs inside the job's worker process, so nothing else can tell
        the user which chapter the extra engines are spending their time on.
        """
        lines = self._engine_lines(status)
        now = time.time()
        if lines == self._last_lines:
            return
        if now - self._last_lines_at < PRERENDER_LOG_SECS:
            return
        self._last_lines = lines
        self._last_lines_at = now
        self.log(lines + f" ({int(status.get('ch_done') or 0)} chapter(s) done)")

    def _report(self) -> None:
        from webui import reader

        job = (tts.ENGINE.cache_status().get("job") or {})
        state = job.get("state")
        if state == "error":
            self.log(f"TTS pre-render error: {job.get('error')}")
            return
        done = int(job.get("ch_done") or 0)
        skipped = job.get("skipped_chapters") or []
        self.log(f"TTS pre-render {state}: {done} chapter(s) cached"
                 + (f", skipped {skipped}" if skipped else ""))


def _as_chapter(value) -> int | None:
    """Chapter bound from a job parameter: blank, 0 or junk means "unset"."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


class _StopRequested(Exception):
    pass


class JobLogHandler(logging.Handler):
    def __init__(self, job, registry, chapter_log=None):
        super().__init__()
        self.job = job
        self.registry = registry
        # Optional tee: the same line filed under the chapter being translated,
        # so "what happened to chapter 371" is a file, not a grep through a job
        # log that has already dropped it (see pytb.chaplog).
        self.chapter_log = chapter_log
        self.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
        )

    def emit(self, record):
        try:
            line = self.format(record)
        except (ValueError, TypeError):
            return
        try:
            self.registry.append_log(self.job, line)
        except Exception:  # noqa: BLE001
            pass
        if self.chapter_log is not None:
            # ``ChapterLog.write`` already swallows its own I/O errors; a bad
            # record (a value that cannot be rendered) is the only other way
            # this can fail, and it must not break the translation either.
            try:
                self.chapter_log.write(line)
            except (OSError, ValueError, TypeError):
                pass


def _run(registry, job, params, engine=None, should_stop=None, launched=None):
    """Worker body. Runs in-process (thread path) or is wrapped by ``_run_proc``
    (subprocess path). ``should_stop`` is consulted cooperatively so a job can
    finish the current chapter cleanly before aborting."""
    should_stop = should_stop or (lambda: job.stop_requested)
    # A stop requested *before* this run was launched belongs to the previous
    # run: a resumed job must not inherit it (reported: "auto stop when click
    # resume"). Anything requested after the launch is a real Stop and stays.
    try:
        if launched is not None and registry.stop_request_before(job.id, launched):
            registry.clear_stop_request(job.id)
            job.stop_requested = False
    except Exception:  # noqa: BLE001
        pass
    job.status = "running"
    # Stamp the owning process: another server (or the one restarting after a
    # crash) can then tell a live run from a stale "running" record, which used
    # to make Resume answer 409 "cannot resume a running job" forever.
    try:
        job.worker_pid = os.getpid()
        job.worker_started = process_started(job.worker_pid)
    except Exception:  # noqa: BLE001
        pass
    registry.save(job)

    chapter_log = ChapterLog(registry.job_dir, job.id)
    handler = JobLogHandler(job, registry, chapter_log)
    # Model input/output goes to the chapter's own file only: judging a bad
    # chapter needs the whole prompt and the whole answer, which the shared job
    # log neither keeps (INFO never reaches it) nor should carry (megabytes).
    set_text_sink(chapter_log.write_io)
    root = logging.getLogger()
    root.addHandler(handler)
    prerender = None
    try:
        params = dict(params)
        config_path = params.pop("config_path", None)
        tts_disk_cache = bool(params.pop("tts_disk_cache", False))
        tts_voice = params.pop("tts_voice", None)
        # Job options for the allowed pre-cache window (both optional).
        precache_from = params.pop("tts_precache_from", None)
        precache_to = params.pop("tts_precache_to", None)
        config = read_config(config_path) if config_path else {}
        if tts_disk_cache:
            # Started before the first chapter is translated: the pool waits
            # for the output file, then follows the translation chapter by
            # chapter instead of queueing them for a sequential worker.
            # Pre-rendering is a bonus: a broken TTS setup must never fail the
            # translation it was asked to accompany.
            try:
                prerender = TtsPreRender(
                    params["output"],
                    should_stop,
                    lambda message: registry.append_log(job, message),
                    tts_voice,
                    ch_from=precache_from,
                    ch_to=precache_to,
                )
                prerender.start()
            except Exception as exc:  # noqa: BLE001
                prerender = None
                registry.append_log(job, f"TTS pre-render skipped: {exc}")

        def cb(event, data):
            if should_stop():
                raise _StopRequested()
            if event == "chapter_start":
                # File every record from here on under this chapter.
                chapter_log.select(
                    data.get("chapter_number") or 0, data.get("title")
                )
            elif event == "chapter_done":
                chapter_log.clear()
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
        registry.append_log(job, "Job stopped: a stop request was received.")
    except Exception as exc:  # noqa: BLE001
        job.error = str(exc)
        job.status = "error"
    finally:
        set_text_sink(None)
        chapter_log.clear()
        if prerender is not None:
            # Nothing more will be translated: after a good run the pool drains
            # the chapters it already has (a stop request ends it now), and the record says
            # "running" until then: Stop has to reach this process.
            if job.status == "done":
                prerender.signal_finished()
            prerender.stop()
        root.removeHandler(handler)
        job.worker_pid = job.worker_started = None
        registry.save(job)


def _run_proc(job_dir: str, job_id: str, params: dict, engine=None, launched=None,
              claim=None):
    """Subprocess entry point. Re-opens the registry from disk (it cannot share
    the parent's in-memory objects under spawn) and reads the cooperative stop
    flag from the persisted JSON, since ``job.stop_requested`` is not shared
    across processes."""
    # Relative import: under spawn the child imports this module as
    # `pytb.runner`, and a bare `registry` only ever resolved because the old
    # flat layout had it on sys.path. It crashed every resumed job at
    # "ModuleNotFoundError: No module named 'registry'".
    from .registry import JobRegistry

    registry = JobRegistry(job_dir, relabel_stale=False)
    job = registry.get(job_id)
    if job is None:
        return
    # The server claimed the run for us. If it died before we got here, another
    # one may have started the job again: then this worker is the extra one.
    if claim is not None and not registry.adopt_run(job_id, claim):
        logging.warning("Job %s: another worker owns this run, not starting", job_id)
        return
    # A run's boundary: stop requests older than this belong to a previous run.
    since = launched if launched is not None else time.time()
    try:
        _run(
            registry,
            job,
            params,
            engine,
            # The marker file is checked first: the worker rewrites the JSON flag
            # with its own copy on every progress event, which used to lose a Stop
            # pressed while a request was in flight. Only a request *after* this
            # run started counts — a stale marker that reappears in the folder
            # (see `paths.migrate_jobs`) used to stop every resumed job.
            should_stop=lambda: registry.stop_requested_after(job_id, since),
            launched=launched,
        )
    finally:
        registry.release_run(job_id, claim)


class RunAlreadyClaimed(RuntimeError):
    """Another worker (perhaps another server's) is running this job."""


def _release_when_dead(registry, job_id: str, process, claim: str) -> None:
    """Free the claim of a worker that was killed before it could do so itself."""
    multiprocessing.connection.wait([process.sentinel])
    process.join(timeout=5)
    registry.release_run(job_id, claim)


def start_job(registry, job, engine=None):
    """Start a translation job. Returns the worker (Thread or Process).

    Uses the claim the caller took with ``registry.claim_run``, or takes one;
    raises ``RunAlreadyClaimed`` when the job is already being run.
    """
    claim = registry.claim_token(job.id)
    if claim is None:
        if not registry.claim_run(job.id):
            raise RunAlreadyClaimed(f"job {job.id} is already running")
        claim = registry.claim_token(job.id)
    launched = time.time()
    try:
        if _USE_PROCESS:
            return _start_process(registry, job, engine, launched, claim)
        return _start_thread(registry, job, engine, launched, claim)
    except BaseException:
        registry.release_run(job.id, claim)
        raise


def _start_process(registry, job, engine, launched, claim):
    p = multiprocessing.Process(
        target=_run_proc,
        args=(registry.job_dir, job.id, dict(job.params), engine, launched, claim),
        daemon=True,
    )
    p.start()
    _PROCS[job.id] = p
    threading.Thread(target=_release_when_dead, args=(registry, job.id, p, claim),
                     name="job-claim", daemon=True).start()
    return p


def _start_thread(registry, job, engine, launched, claim):
    def body():
        try:
            _run(registry, job, dict(job.params), engine, launched=launched)
        finally:
            registry.release_run(job.id, claim)

    t = threading.Thread(target=body, daemon=True)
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
