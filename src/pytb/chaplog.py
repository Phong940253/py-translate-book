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
#: Cap for one chapter's model-I/O file (``<nnnn>.io.log``). A chapter is a
#: handful of requests, so a few hundred kB is normal; a pathological retry loop
#: must not fill the disk.
MAX_IO_BYTES = 4 * 1024 * 1024
#: Bytes kept when the I/O file goes over the cap.
KEEP_IO_BYTES = 3 * 1024 * 1024
IO_SUFFIX = ".io.log"

_CHAPTER_RE = re.compile(r"\d{1,6}")
#: A job id becomes a folder name here too, so it is checked before the join:
#: ``ChapterLog`` is also driven from worker code and from delete, and neither
#: path must be able to build ``../../x.ch`` out of a bad id.
_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def chapter_dir(job_dir: str, job_id: str) -> str:
    return os.path.join(job_dir, f"{job_id}.ch")


def chapter_path(job_dir: str, job_id: str, chapter: int) -> str | None:
    """Path of one chapter's log, or ``None`` for a name we refuse."""
    return _number_path(job_dir, job_id, chapter, ".log")


def chapter_io_path(job_dir: str, job_id: str, chapter: int) -> str | None:
    """Path of one chapter's model input/output file."""
    return _number_path(job_dir, job_id, chapter, IO_SUFFIX)


def _number_path(job_dir: str, job_id: str, chapter: int, suffix: str) -> str | None:
    try:
        number = int(chapter)
    except (TypeError, ValueError):
        return None
    if not _CHAPTER_RE.fullmatch(str(number)) or number < 1:
        return None
    if not _JOB_ID_RE.fullmatch(str(job_id or "")):
        return None
    return os.path.join(chapter_dir(job_dir, job_id), f"{number:04d}{suffix}")


def _read_tail(path: str | None, limit: int) -> str | None:
    """Read at most ``limit`` bytes from the end of ``path``."""
    if not path:
        return None
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            if size > limit:
                f.seek(size - limit)
                f.readline()  # drop the half line the seek landed in
            return f.read()
    except OSError:
        return None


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
        return _read_tail(path, MAX_READ_BYTES)

    # -- model input / output -------------------------------------------
    def write_io(self, label: str, text: str) -> None:
        """File one model request or answer under the chapter being translated.

        Installed as ``logging_utils.set_text_sink``, so every engine that calls
        ``log_text`` lands here with the text *untruncated*: this is the file
        someone reads to see what the model was asked and what it answered.
        """
        chapter = self.chapter
        if chapter is None:
            return
        path = chapter_io_path(self.job_dir, self.job_id, chapter)
        if not path:
            return
        body = "" if text is None else str(text)
        block = f"=== {label} ({len(body)} chars) ===\n{body.rstrip()}\n"
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(block)
            if os.path.getsize(path) > MAX_IO_BYTES:
                self._trim_io(path)
        except OSError:
            return

    def read_io(self, chapter: int) -> str | None:
        """The chapter's model-I/O text, or ``None`` when it has no file."""
        path = chapter_io_path(self.job_dir, self.job_id, chapter)
        return _read_tail(path, MAX_IO_BYTES)

    def _trim_io(self, path: str) -> None:
        """Keep the newest ``KEEP_IO_BYTES``, cut on a block boundary."""
        try:
            with open(path, "rb") as f:
                f.seek(max(0, os.path.getsize(path) - KEEP_IO_BYTES))
                tail = f.read()
        except OSError:
            return
        marker = "=== [older requests dropped: this chapter's I/O file hit its cap] ===\n"
        start = tail.find(b"=== ")
        text = marker.encode("utf-8") + (tail[start:] if start > 0 else tail)
        try:
            with open(path, "wb") as f:
                f.write(text)
        except OSError:
            return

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
