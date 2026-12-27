"""Who may run a job: one claim file per job, checked against live processes.

Resume used to look at the status and then start a worker, so two clicks (or two
servers sharing ``var/jobs``) started two workers on one EPUB. A claim,
``<job_id>.run``, names the process that owns the run:

1. the server claims the job, so nobody else can start it while the worker is
   still being spawned;
2. the worker adopts the claim, so it lives exactly as long as the run does;
3. the run ends and the claim is removed.

A claim whose process is gone counts for nothing, so a crash at any point leaves
the job resumable. All reads and writes happen under one OS file lock, which the
system drops by itself when its holder dies.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from contextlib import contextmanager

if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)
    _KERNEL.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _KERNEL.OpenProcess.restype = wintypes.HANDLE
    _KERNEL.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _KERNEL.GetProcessTimes.argtypes = (
        (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4)
    _KERNEL.CloseHandle.argtypes = (wintypes.HANDLE,)
    _OPEN_FLAGS = 0x00100000 | 0x1000   # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    _ACCESS_DENIED = 5
    _WAIT_TIMEOUT = 0x102               # still running
else:
    import fcntl

_LOCK_NAME = "claims.lock"
_LOCK_SECONDS = 10.0


def _pid(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def process_started(pid) -> str | None:
    """An opaque start-time mark of a process, or None when it is unknown.

    Process ids are reused (soon, after a reboot); id plus start time is not.
    """
    pid = _pid(pid)
    if not pid:
        return None
    if os.name != "nt":
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as handle:
                # The name in parentheses may hold spaces; starttime is field 22.
                return handle.read().rsplit(")", 1)[1].split()[19]
        except (OSError, IndexError):
            return None                 # no /proc (macOS): the pid has to do
    handle = _KERNEL.OpenProcess(_OPEN_FLAGS, False, pid)
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not _KERNEL.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        _KERNEL.CloseHandle(handle)


def pid_alive(pid, started: str | None = None) -> bool:
    """Does process ``pid`` exist, whichever server started it?

    With ``started`` (from ``process_started``) an unrelated process that was
    given the same id later does not count.
    """
    pid = _pid(pid)
    if not pid:
        return False
    if os.name == "nt":
        handle = _KERNEL.OpenProcess(_OPEN_FLAGS, False, pid)
        if not handle:
            # Another account's process exists too, we just may not open it.
            return ctypes.get_last_error() == _ACCESS_DENIED
        try:
            if _KERNEL.WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT:
                return False
        finally:
            _KERNEL.CloseHandle(handle)
    else:
        try:
            os.kill(pid, 0)
        except PermissionError:
            pass                        # exists, under another account
        except (OSError, OverflowError):
            return False
    now = process_started(pid) if started else None
    return now is None or now == started


class RunClaims:
    """The claim files of one job folder."""

    def __init__(self, job_dir: str):
        self.job_dir = job_dir
        self._mine: dict[str, str] = {}     # job id -> token this process holds
        self._thread_lock = threading.Lock()

    def path(self, job_id: str) -> str:
        return os.path.join(self.job_dir, job_id + ".run")

    @contextmanager
    def _locked(self):
        """Exclude every other thread and server process using this folder."""
        with self._thread_lock, open(
                os.path.join(self.job_dir, _LOCK_NAME), "a+b") as handle:
            deadline = time.monotonic() + _LOCK_SECONDS
            while True:
                try:
                    if os.name == "nt":
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.01)
            try:
                yield
            finally:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_UN)

    def _read(self, job_id: str) -> dict:
        """The claim, or ``{}``: writes are locked, so a torn file is a crash."""
        try:
            with open(self.path(job_id), encoding="utf-8") as handle:
                claim = json.load(handle)
        except (FileNotFoundError, ValueError):
            return {}
        return claim if isinstance(claim, dict) else {}

    def _write(self, job_id: str, token: str) -> None:
        pid = os.getpid()
        with open(self.path(job_id), "w", encoding="utf-8") as handle:
            json.dump({"pid": pid, "started": process_started(pid), "token": token}, handle)

    def held(self, job_id: str) -> bool:
        """Does a live process own this job's run?"""
        with self._locked():
            claim = self._read(job_id)
        return pid_alive(claim.get("pid"), claim.get("started"))

    def take(self, job_id: str, is_running) -> bool:
        """Claim the run for this process; exactly one caller gets True.

        ``is_running()`` is asked under the lock whether the job's record shows
        a live worker, which is how a run without a claim file is noticed.
        """
        with self._locked():
            claim = self._read(job_id)
            if pid_alive(claim.get("pid"), claim.get("started")) or is_running():
                return False
            token = uuid.uuid4().hex
            self._write(job_id, token)
            self._mine[job_id] = token
            return True

    def token(self, job_id: str) -> str | None:
        """The token of a claim this process took and has not released."""
        return self._mine.get(job_id)

    def adopt(self, job_id: str, token: str) -> bool:
        """Make this process the owner. False when the claim went to someone else.

        That happens when the server died while its worker was still starting:
        the job was free to be claimed again, and this worker must not run.
        """
        with self._locked():
            if self._read(job_id).get("token") != token:
                return False
            self._write(job_id, token)
            self._mine[job_id] = token
            return True

    def release(self, job_id: str, token: str | None = None) -> None:
        """Give the claim back; a later run's claim is left alone."""
        if not os.path.isdir(self.job_dir):
            return                          # the folder went, and the claim with it
        with self._locked():
            token = token or self._mine.get(job_id)
            if token is None:
                return
            if self._mine.get(job_id) == token:
                del self._mine[job_id]
            if self._read(job_id).get("token") == token:
                self._erase(job_id)

    def _erase(self, job_id: str) -> None:
        # Windows refuses to delete a file a scanner has open. The owner may be
        # this long-lived server, so a claim left behind would block the job
        # until a restart: empty it first, which counts as no claim.
        path = self.path(job_id)
        for attempt in range(5):
            try:
                with open(path, "w", encoding="utf-8"):
                    pass
                break
            except OSError:
                if attempt == 4:
                    raise
                time.sleep(0.05)
        try:
            os.remove(path)
        except OSError as exc:
            logging.info("Job %s: empty claim file left behind: %s", job_id, exc)
