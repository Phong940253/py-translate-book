"""One log file per chapter of a translation job.

The job log answers "what happened to *this* job"; it could not answer "what
happened to chapter 371", because its lines carry no chapter number and it is
capped to the newest few thousand lines — on a 670-chapter book the early
chapters are gone by the end. A chapter's warnings, name normalisations and
chunk retries are exactly what someone rereading a bad chapter wants, so the
job log handler now tees every record into the file of the chapter that is
being translated at that moment.

Files live beside the job record, in ``<job_dir>/<job_id>.ch/<nnnn>.log``: the
job folder keeps its flat ``<id>.json`` / ``<id>.log`` layout (the registry
walks it by extension), and deleting a job takes the whole folder with it.

Nothing here may break a translation: a chapter log is diagnostics, so every
path swallows its own I/O errors.
"""

from __future__ import annotations

import os
import re

#: Cap per chapter. A single chapter normally logs a handful of lines; a
#: pathological retry loop must not fill the disk.
MAX_LINES = 4000
#: Lines kept when a file goes over the cap (matches the job log's behaviour).
KEEP_LINES = 3000
#: How much of a chapter log the API returns (bytes).
MAX_READ_BYTES = 512 * 1024

_CHAPTER_RE = re.compile(r"\d{1,6}")
#: A job id becomes a folder name here too, so it is checked before the join:
#: ``ChapterLog`` is also driven from worker code and from delete, and neither
#: path must be able to build ``../../x.ch`` out of a bad id.
_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def chapter_dir(job_dir: str, job_id: str) -> str:
    return os.path.join(job_dir, f"{job_id}.ch")


def chapter_path(job_dir: str, job_id: str, chapter: int) -> str | None:
    """Path of one chapter's log, or ``None`` for a name we refuse."""
    try:
        number = int(chapter)
    except (TypeError, ValueError):
        return None
    if not _CHAPTER_RE.fullmatch(str(number)) or number < 1:
        return None
    if not _JOB_ID_RE.fullmatch(str(job_id or "")):
        return None
    return os.path.join(chapter_dir(job_dir, job_id), f"{number:04d}.log")


class ChapterLog:
    """Tee of the job log into ``<job_id>.ch/<nnnn>.log``.

    ``select()`` runs on every ``chapter_start`` event and points the writer at
    that chapter's file; ``write()`` is called from the job's log handler, so a
    record is filed under the chapter that was being translated when it was
    emitted (no timestamps needed, no guessing).
    """

    def __init__(self, job_dir: str, job_id: str):
        self.job_dir = job_dir
        self.job_id = job_id
        self.chapter: int | None = None

    # -- writing ---------------------------------------------------------
    def select(self, chapter: int, title: str | None = None) -> None:
        try:
            number = int(chapter)
        except (TypeError, ValueError):
            return
        if number < 1:
            return
        path = chapter_path(self.job_dir, self.job_id, number)
        if not path:
            return
        self.chapter = number
        if not title:
            return
        self.write(f"--- chapter {number}: {title} ---")

    def clear(self) -> None:
        """Stop filing records (the job finished or moved past the chapter)."""
        self.chapter = None

    def write(self, line: str) -> None:
        chapter = self.chapter
        if chapter is None:
            return
        path = chapter_path(self.job_dir, self.job_id, chapter)
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line.rstrip("\n") + "\n")
            if self._lines(path) % 500 == 0:
                self._trim(path)
        except OSError:
            return

    def _lines(self, path: str) -> int:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return sum(1 for _ in f)
        except OSError:
            return 0

    def _trim(self, path: str) -> None:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
            if len(lines) <= MAX_LINES:
                return
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines[-KEEP_LINES:]) + "\n")
        except OSError:
            return

    # -- reading ---------------------------------------------------------
    def read(self, chapter: int) -> str | None:
        """The chapter's log text, or ``None`` when it has no file."""
        path = chapter_path(self.job_dir, self.job_id, chapter)
        if not path:
            return None
        try:
            size = os.path.getsize(path)
        except OSError:
            return None
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                if size > MAX_READ_BYTES:
                    f.seek(size - MAX_READ_BYTES)
                    f.readline()  # drop the half line the seek landed in
                return f.read()
        except OSError:
            return None

    def chapters(self) -> list[int]:
        """Chapter numbers that have a log file (oldest first)."""
        folder = chapter_dir(self.job_dir, self.job_id)
        try:
            names = os.listdir(folder)
        except OSError:
            return []
        numbers = []
        for name in names:
            if not name.endswith(".log"):
                continue
            stem = name[:-4]
            if _CHAPTER_RE.fullmatch(stem):
                numbers.append(int(stem))
        return sorted(numbers)

    def remove(self) -> None:
        """Drop every chapter log of this job (called when the job is deleted)."""
        folder = chapter_dir(self.job_dir, self.job_id)
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for name in names:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                continue
        try:
            os.rmdir(folder)
        except OSError:
            pass
