"""In-memory + on-disk registry of translation jobs.

Logs are appended to ``<id>.log`` (text) while metadata (status, params,
progress, result, error) lives in ``<id>.json`` so jobs survive a server
reload. A small per-job lock guards the in-memory log buffer.
"""

import copy
import json
import logging
import os
import re
import threading
import time
import uuid

from .diff import diff_chunk, chunk_structure

# Records live in the data folder (var/jobs), not inside the package: the old
# location meant `pip install` could ship them and deleting webui/ lost the
# history. PYTB_JOB_DIR still overrides, and migrate_jobs() copies anything the
# previous version left behind.
from . import paths
from .chaplog import ChapterLog
from .epub_utils import replace_with_retry
from .runclaim import RunClaims, pid_alive

JOB_DIR = paths.job_dirs()[0]

# In-memory caps.
MAX_LOG_LINES = 3000
MAX_EVENTS = 3000
# How many of the newest log lines a fresh monitor view receives. The client
# keeps the same amount in the DOM, so a huge log file never floods it.
LOG_TAIL_LINES = 1000
# On-disk log cap: truncate to this many newest lines when the file exceeds it.
MAX_DISK_LOG_LINES = 4000

# Swap attempts while a job is still going (~1.5 s): the next progress event
# writes the record again, so a locked file must not stall the translation. The
# last write of a run gets the full patience of ``replace_with_retry``.
_LIVE_SAVE_TRIES = 6

# A job id becomes a filename, so it is validated here as well as at the HTTP
# boundary: an id of "..\\..\\package" used to make Delete remove any .json on
# the disk. Two checks because the registry is also driven from worker code.
JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def valid_job_id(jid: object) -> bool:
    return bool(JOB_ID_RE.fullmatch(str(jid or "")))


class Job:
    def __init__(self, job_id: str, params: dict):
        self.id = job_id
        self.created_at = time.time()
        self.status = "queued"  # queued | running | done | error | stopped | interrupted
        self.params = params
        self.log_lines: list[str] = []
        self.events: list = []
        self.progress: dict = {}
        self.result = None
        self.error = None
        self.stop_requested = False
        # PID of the worker process that owns this run, written when it starts
        # and cleared when it ends. A second server process (or the same one
        # after a restart) uses it to tell a live run from a dead record.
        self.worker_pid = None
        # Start time of that process: ids are reused, above all after a reboot.
        self.worker_started = None
        self._lock = threading.Lock()
        # Saves of one job go out one at a time: a retried swap must not land
        # an older snapshot on top of a newer one.
        self._save_lock = threading.Lock()

    def meta(self) -> dict:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "status": self.status,
            "params": self.params,
            "progress": self.progress,
            "result": self.result,
            "error": self.error,
            "stop_requested": self.stop_requested,
            "worker_pid": self.worker_pid,
            "worker_started": self.worker_started,
        }


class JobRegistry:
    def __init__(self, job_dir: str = JOB_DIR, relabel_stale: bool = True):
        self.job_dir = job_dir
        self.relabel_stale = relabel_stale
        os.makedirs(job_dir, exist_ok=True)
        if os.path.realpath(job_dir) == os.path.realpath(paths.job_dirs()[0]):
            paths.migrate_jobs()
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._claims = RunClaims(job_dir)
        self._load_all()

    def _meta_path(self, jid: str) -> str:
        if not valid_job_id(jid):
            raise ValueError("invalid job id")
        return os.path.join(self.job_dir, jid + ".json")

    def _log_path(self, jid: str) -> str:
        if not valid_job_id(jid):
            raise ValueError("invalid job id")
        return os.path.join(self.job_dir, jid + ".log")

    def last_activity(self, jid: str) -> float:
        """Epoch seconds of the newest write to this job's record or log.

        The worker rewrites its JSON on every progress event and appends to the
        log constantly, so this doubles as a heartbeat that any server process
        can read — the in-memory ``_THREADS``/``_PROCS`` map only knows about
        runs this process started.
        """
        newest = 0.0
        for path in (self._meta_path(jid), self._log_path(jid)):
            try:
                newest = max(newest, os.path.getmtime(path))
            except OSError:
                pass
        return newest

    def _load_all(self) -> None:
        for fn in os.listdir(self.job_dir):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(self.job_dir, fn), "r", encoding="utf-8") as f:
                    m = json.load(f)
                job = Job(m["id"], m.get("params", {}))
                job.created_at = m.get("created_at", job.created_at)
                loaded_status = m.get("status", "queued")
                # A "running" or "queued" record whose worker is gone is dead:
                # relabel it "interrupted" so the UI does not show a stuck
                # "running". One with a live owner belongs to another server on
                # the same folder (or to a worker that outlived its server);
                # relabelling it invited a Resume and a second worker.
                # (Skipped for workers started by this very process: a child
                # re-opening the registry must not relabel its own job.)
                if (self.relabel_stale and loaded_status in ("running", "queued")
                        and not self._has_live_owner(m)):
                    m["worker_pid"] = m["worker_started"] = None
                    loaded_status = "interrupted"
                job.status = loaded_status
                job.progress = m.get("progress", {}) or {}
                job.result = m.get("result")
                job.error = m.get("error")
                job.stop_requested = m.get("stop_requested", False)
                try:
                    job.worker_pid = int(m.get("worker_pid") or 0) or None
                except (TypeError, ValueError):
                    job.worker_pid = None
                job.worker_started = m.get("worker_started")
                self.jobs[job.id] = job
                # Only a relabelled record changed. Every worker opens the
                # registry too, and rewriting all records there could undo what
                # another job's worker had just saved.
                if loaded_status != m.get("status"):
                    self.save(job)
            except Exception:  # noqa: BLE001
                pass

    # -- run ownership -----------------------------------------------------
    @staticmethod
    def _worker_alive(meta: dict | None) -> bool:
        """Does the record name a worker process that still exists?"""
        meta = meta or {}
        return (meta.get("status") in ("running", "queued")
                and pid_alive(meta.get("worker_pid"), meta.get("worker_started")))

    def _has_live_owner(self, meta: dict) -> bool:
        # The claim covers the moment before a new worker has written its PID.
        return self._worker_alive(meta) or self._claims.held(str(meta.get("id")))

    def claim_run(self, jid: str) -> bool:
        """Reserve the right to start this job; True for exactly one caller.

        Holds across threads and across servers sharing the folder. After True,
        either ``runner.start_job`` (which then releases the claim when the run
        ends or cannot start) or ``release_run`` must follow.
        """
        if not valid_job_id(jid):
            raise ValueError("invalid job id")
        return self._claims.take(jid, lambda: self._worker_alive(self.load_meta(jid)))

    def claim_token(self, jid: str) -> str | None:
        """Token of the claim this process holds on ``jid``, if any."""
        return self._claims.token(jid)

    def adopt_run(self, jid: str, token: str) -> bool:
        """Worker side: take over the claim its server made for it."""
        return self._claims.adopt(jid, token)

    def release_run(self, jid: str, token: str | None = None) -> None:
        """End a claim. Safe to repeat, and never ends a later run's claim."""
        self._claims.release(jid, token)

    def create(self, params: dict) -> Job:
        jid = uuid.uuid4().hex[:8]
        job = Job(jid, params)
        with self._lock:
            self.jobs[jid] = job
        self.save(job)
        return job

    def get(self, jid: str):
        with self._lock:
            return self.jobs.get(jid)

    def load_meta(self, jid: str) -> dict | None:
        """Read a single job's metadata file (no relabeling, no caching).

        Used by the SSE stream and by cross-process (subprocess) workers, which
        cannot share the parent process's in-memory Job objects.
        """
        for attempt in range(3):
            try:
                with open(self._meta_path(jid), "r", encoding="utf-8") as f:
                    return json.load(f)
            except PermissionError:
                time.sleep(0.02 * (attempt + 1))  # Windows: caught mid-swap
            except Exception:  # noqa: BLE001
                return None
        return None

    def reload(self, jid: str):
        """Re-read one job's state from disk into the cached Job object.

        A worker that runs in a subprocess (the default) writes the job's JSON
        itself, so this process's in-memory copy goes stale the moment a job
        fails or finishes: the UI (which reads the file) showed "error" while
        the resume endpoint (which used the cached object) still saw "running"
        and refused with 409.  Callers must only reload when no worker of this
        process owns the job -- see core_runner.job_is_alive().
        """
        job = self.get(jid)
        meta = self.load_meta(jid)
        if job is None or meta is None:
            return job
        with job._lock:
            job.status = meta.get("status", job.status)
            job.progress = meta.get("progress", job.progress) or {}
            job.result = meta.get("result", job.result)
            job.error = meta.get("error", job.error)
            job.stop_requested = meta.get("stop_requested", job.stop_requested)
            job.worker_pid = meta.get("worker_pid")
            job.worker_started = meta.get("worker_started")
        return job

    def all(self) -> list:
        with self._lock:
            return sorted(self.jobs.values(), key=lambda j: j.created_at, reverse=True)

    def save(self, job: Job) -> None:
        """Write the job JSON through a temp file + rename.

        The worker process rewrites a 50 KB+ file on every progress event while
        the web UI polls it every couple of seconds, so a plain truncate+write
        could hand a reader a half-written file (or destroy the record if the
        process died mid-write). ``os.replace`` makes the swap atomic: readers
        see either the old file or the new one.
        """
        final = job.status not in ("queued", "running")
        with job._save_lock:
            with job._lock:
                meta = copy.deepcopy(job.meta())
            self._write_meta(job.id, meta, final=final)

    def _write_meta(self, jid: str, meta: dict, final: bool = True) -> None:
        """Swap the record in, waiting out a reader that holds the old one.

        On Windows the replace is refused while the UI has the file open. A
        dropped write used to leave a finished job "running" for good.
        """
        path = self._meta_path(jid)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            if final:
                replace_with_retry(tmp, path)
            else:
                replace_with_retry(tmp, path, tries=_LIVE_SAVE_TRIES)
        except Exception as exc:  # noqa: BLE001 — a record must not stop a job
            logging.warning("Job %s: its record could not be saved: %s", jid, exc)
            try:
                os.remove(tmp)
            except OSError:
                pass

    # -- stop requests -----------------------------------------------------
    def _stop_path(self, jid: str) -> str:
        """Marker file of a stop request (``<job>.stop``).

        The flag also lives in the job JSON, but that file is rewritten by the
        worker on every progress event with its own copy of the flag — a stale
        copy could therefore erase a fresh "Stop" (or, after a resume, a stale
        True could kill the new run a few seconds in). A marker file is written
        by whoever asks and removed only by whoever starts the run, so neither
        side can silently undo the other.
        """
        if not valid_job_id(jid):
            raise ValueError("invalid job id")
        return os.path.join(self.job_dir, f"{jid}.stop")


    def request_stop(self, job: Job) -> None:
        """Ask the run to stop, keeping the progress its worker has saved."""
        # A subprocess worker reports to the file only, so this process's copy
        # is as old as the launch; saving it as is erased the job's progress.
        if (self.load_meta(job.id) or {}).get("worker_pid") != os.getpid():
            self.reload(job.id)
        job.stop_requested = True
        self.save(job)
        try:
            os.makedirs(self.job_dir, exist_ok=True)
            with open(self._stop_path(job.id), "w", encoding="utf-8") as f:
                f.write(str(time.time()))
        except OSError:
            pass

    def clear_stop_request(self, jid: str) -> None:
        """Forget a stop request — used when a run starts or is resumed."""
        try:
            os.remove(self._stop_path(jid))
        except OSError:
            pass
        with self._lock:
            job = self.jobs.get(jid)
        if job is not None:
            if job.stop_requested:
                job.stop_requested = False
                self.save(job)
            return
        meta = self.load_meta(jid)
        if meta and meta.get("stop_requested"):
            meta["stop_requested"] = False
            self._write_meta(jid, meta)

    def stop_request_before(self, jid: str, since: float) -> bool:
        """True when a stop was requested *before* ``since``.

        A run that starts later must not inherit such a request (that is the
        "resumed job stops by itself" bug); a request made after the run was
        launched must still be honoured (Stop pressed right after Start).
        """
        try:
            with open(self._stop_path(jid), encoding="utf-8") as f:
                sent = float(f.read().strip() or 0)
        except FileNotFoundError:
            sent = None
        except (OSError, ValueError):
            sent = 0.0
        if sent is not None:
            return sent < since
        meta = self.load_meta(jid) or {}
        if not meta.get("stop_requested"):
            return False
        try:
            written = os.path.getmtime(self._meta_path(jid))
        except OSError:
            return False
        return written < since

    def stop_requested_after(self, jid: str, since: float) -> bool:
        """True only for a stop requested *after* ``since`` (a run's launch).

        The subprocess worker polls this instead of ``stop_requested_now``: a
        marker that predates the run is an artefact (an old file copied back
        into the folder, a clock skew) and must not kill a run that the user
        deliberately resumed.
        """
        try:
            with open(self._stop_path(jid), encoding="utf-8") as f:
                sent = float(f.read().strip() or 0)
        except FileNotFoundError:
            sent = None
        except (OSError, ValueError):
            sent = 0.0
        if sent is not None:
            return sent >= since
        meta = self.load_meta(jid) or {}
        if not meta.get("stop_requested"):
            return False
        try:
            return os.path.getmtime(self._meta_path(jid)) >= since
        except OSError:
            return False

    def stop_requested_now(self, jid: str) -> bool:
        """True while a stop has been requested for ``jid``."""
        if os.path.exists(self._stop_path(jid)):
            return True
        return bool((self.load_meta(jid) or {}).get("stop_requested"))

    def append_log(self, job: Job, line: str) -> None:
        with job._lock:
            job.log_lines.append(line)
            if len(job.log_lines) > MAX_LOG_LINES:
                job.log_lines.pop(0)
        try:
            with open(self._log_path(job.id), "a", encoding="utf-8") as f:
                f.write(line + "\n")
            # Periodically truncate the on-disk log to prevent unbounded growth.
            # Every 200 appends, check the line count and trim if needed.
            if hasattr(job, "_log_appends"):
                job._log_appends += 1
            else:
                job._log_appends = 1
            if job._log_appends % 200 == 0:
                self._truncate_log(job.id)
        except Exception:  # noqa: BLE001
            pass

    def _truncate_log(self, jid: str) -> None:
        """Trim the on-disk log file to the newest MAX_DISK_LOG_LINES lines."""
        path = self._log_path(jid)
        try:
            if not os.path.exists(path):
                return
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            if len(lines) <= MAX_DISK_LOG_LINES:
                return
            trimmed = lines[-MAX_DISK_LOG_LINES:]
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(trimmed) + "\n")
        except Exception:  # noqa: BLE001
            pass

    # -- per-chapter logs ---------------------------------------------
    def chapter_log(self, jid: str) -> ChapterLog | None:
        """Reader/writer for ``jid``'s per-chapter logs (``None`` for a bad id)."""
        if not valid_job_id(jid):
            return None
        return ChapterLog(self.job_dir, jid)

    def read_chapter_log(self, jid: str, chapter: int) -> str | None:
        """Text of one chapter's log, or ``None`` when it has no file."""
        log = self.chapter_log(jid)
        return log.read(chapter) if log is not None else None

    def read_chapter_io(self, jid: str, chapter: int) -> str | None:
        """Text of one chapter's model input/output, or ``None``."""
        log = self.chapter_log(jid)
        return log.read_io(chapter) if log is not None else None

    def chapters_with_log(self, jid: str) -> list[int]:
        """Chapter numbers that already have a log file (oldest first)."""
        log = self.chapter_log(jid)
        return log.chapters() if log is not None else []

    def record_event(self, job: Job, event: str, data: dict) -> None:
        with job._lock:
            job.events.append((event, data))
            if len(job.events) > MAX_EVENTS:
                job.events.pop(0)
            if isinstance(job.progress, dict):
                if event == "job_started":
                    job.progress = {
                        "total_chapters": data.get("total_chapters"),
                        "start": data.get("start"),
                        "end": data.get("end"),
                        "effective_start": data.get("effective_start"),
                        "current_chapter": None,
                    }
                elif event == "chapter_start":
                    job.progress["current_chapter"] = data.get("chapter_number")
                    job.progress["current_title"] = data.get("title")
                    job.progress["index"] = data.get("index")
                    job.progress["total"] = data.get("total")
                elif event == "chapter_done":
                    job.progress["last_completed"] = data.get("chapter_number")
                elif event == "chunk_progress":
                    job.progress["chunk_index"] = data.get("index")
                    job.progress["chunk_total"] = data.get("total")
                    job.progress["current_chapter"] = data.get("chapter")
                    stats = data.get("stats") or {}
                    job.progress["api"] = {
                        "calls": stats.get("api_calls", 0),
                        "total_ms": stats.get("api_time_total_ms", 0.0),
                        "last_ms": stats.get("api_time_last_ms", 0.0),
                        "avg_ms": stats.get("api_time_avg_ms", 0.0),
                    }
                    cc = stats.get("current_chunk")
                    if cc:
                        job.progress["current_chunk"] = {
                            "chapter": cc.get("chapter"),
                            "index": cc.get("index"),
                            "total": cc.get("total"),
                            "source": cc.get("source"),
                            "translated": cc.get("translated"),
                            "payload": cc.get("payload"),
                            "answer": cc.get("answer"),
                            "api_ms": cc.get("api_ms"),
                            "status": cc.get("status"),
                            "attempt": cc.get("attempt"),
                            "error": cc.get("error"),
                            "diff": diff_chunk(
                                cc.get("source") or "", cc.get("translated") or ""
                            ),
                            "structure": chunk_structure(
                                cc.get("source") or "", cc.get("translated") or ""
                            ),
                        }
                elif event == "job_done":
                    job.progress["done"] = True
        self.save(job)

    def delete(self, jid: str) -> bool:
        """Forget a job and remove its metadata + log files.

        The translation artifacts (output EPUB, checkpoint, *.rules.json) are
        deliberately left alone: deleting a job record must never destroy a
        book. Returns True when the job existed.
        """
        with self._lock:
            job = self.jobs.pop(jid, None)
        if job is not None:
            job.events = []
            job.log_lines = []
        removed = False
        # The per-chapter log folder is part of the record: deleting a job takes
        # its diagnostics with it, never the book it translated.
        # ``ChapterLog.remove`` swallows its own I/O errors, so a permission
        # problem on one file cannot block the delete.
        ChapterLog(self.job_dir, jid).remove()
        doomed = [self._meta_path(jid), self._log_path(jid), self._stop_path(jid),
                  self._claims.path(jid)]
        current, legacy = paths.job_dirs()
        if os.path.realpath(self.job_dir) == os.path.realpath(current):
            # migrate_jobs() copies, so the original is still there and would
            # bring the deleted job back at the next start.
            doomed += [os.path.join(legacy, jid + ext) for ext in (".json", ".log")]
        for path in doomed:
            try:
                os.remove(path)
                removed = True
            except FileNotFoundError:
                pass
            except OSError:
                pass
        return job is not None or removed
