"""SQLite index behind the library page.

The library used to be assembled on every request: list every EPUB, parse its
metadata, count its chapters and cross-reference every checkpoint and job file,
then group the result in memory for 5 minutes. Measured on this machine (94
EPUBs, 55 cards) a cold build took **33 s**; a warm cache answered in 0.2 s, but
the cache key is a fingerprint of every ``*.checkpoint.json`` mtime — so while a
translation job is running, every finished chapter invalidated it and the next
library visit paid the full rebuild again.

This module keeps the same information in ``cache/library.sqlite3`` (WAL, next
to the TTS manifest). The rules are the ones the TTS cache already proved:

* **The files are the truth, the index is disposable.** Deleting the database
  rebuilds it; nothing here is authoritative.
* **Scan incrementally.** A file is re-read only when ``(mtime_ns, size)``
  changed, so a checkpoint update costs one JSON read instead of an EPUB parse.
* **Never block a request.** :meth:`LibraryIndex.refresh_async` scans in a
  daemon thread; the API answers from whatever rows exist.
* **Identities survive renames.** ``content_key`` (sha1 of the size + the first
  megabyte) names the same book after a move, where the old path-based grouping
  split it into two cards.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time

from webui import books as book_store
from webui import reader

_DB_NAME = "library.sqlite3"
_DB_SCHEMA = "2"
_DB_TIMEOUT = 30.0

_DB_SQL = """
CREATE TABLE IF NOT EXISTS meta(
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS file(
    path          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    dir           TEXT NOT NULL,
    size          INTEGER,
    mtime_ns      INTEGER,
    content_key   TEXT,
    title         TEXT,
    author        TEXT,
    language      TEXT,
    chapters      INTEGER,
    source_path   TEXT,
    kind          TEXT NOT NULL DEFAULT 'source',
    status        TEXT NOT NULL DEFAULT 'untranslated',
    last_chapter  INTEGER DEFAULT 0,
    total_chapter INTEGER DEFAULT 0,
    pct           INTEGER DEFAULT 0,
    audio_chapters INTEGER DEFAULT 0,
    audio_bytes   INTEGER DEFAULT 0,
    pos_chapter   INTEGER DEFAULT 0,
    pos_pct       INTEGER DEFAULT 0,
    pos_at        REAL DEFAULT 0,
    group_key     TEXT,
    created_at    REAL,
    modified_at   REAL,
    scanned_at    REAL
);

CREATE INDEX IF NOT EXISTS file_group   ON file(group_key);
CREATE INDEX IF NOT EXISTS file_content ON file(content_key);

CREATE TABLE IF NOT EXISTS chapter(
    book_key TEXT NOT NULL,
    n        INTEGER NOT NULL,
    title    TEXT,
    chars    INTEGER,
    PRIMARY KEY(book_key, n)
);

CREATE TABLE IF NOT EXISTS collection(
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    created_at REAL
);

CREATE TABLE IF NOT EXISTS collection_book(
    collection_id INTEGER NOT NULL,
    book_key      TEXT NOT NULL,
    added_at      REAL,
    PRIMARY KEY(collection_id, book_key)
);

CREATE TABLE IF NOT EXISTS search_result(
    query    TEXT NOT NULL,
    book_key TEXT NOT NULL,
    n        INTEGER NOT NULL,
    title    TEXT,
    snippet  TEXT,
    hits     INTEGER,
    at       REAL,
    PRIMARY KEY(query, book_key, n)
);

CREATE TABLE IF NOT EXISTS search_job(
    query       TEXT PRIMARY KEY,
    state       TEXT,
    scanned     INTEGER DEFAULT 0,
    total       INTEGER DEFAULT 0,
    hits        INTEGER DEFAULT 0,
    error       TEXT,
    started_at  REAL,
    finished_at REAL
);
"""

_AUDIO_TTL = 60.0
_SEARCH_FRESH_SECS = 60.0
_CONTENT_KEY_BYTES = 1 << 20

_RANK_ORDER = {"untranslated": 0, "partial": 1, "assumed": 2, "done": 3}
_STATE_FOR_STATUS = {
    "done": "done",
    "partial": "partial",
    "assumed": "assumed",
    "untranslated": "untranslated",
}


def book_key_for(group_key: str) -> str:
    """Stable, path-free id for one library card."""
    return hashlib.sha1((group_key or "").encode("utf-8")).hexdigest()[:16]


def _content_key(path: str, size: int) -> str:
    digest = hashlib.sha1()
    digest.update(str(size).encode("ascii"))
    try:
        with open(path, "rb") as f:
            digest.update(f.read(_CONTENT_KEY_BYTES))
    except OSError:
        return ""
    return digest.hexdigest()[:20]


def _whole(value) -> int:
    """``value`` as an int, 0 for anything that is not a finite number."""
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _reader_position(path: str):
    """(chapter, percent, timestamp) from the reader's sidecar, if any."""
    state_path = reader.state_path_for(path)
    try:
        mtime = os.path.getmtime(state_path)
    except OSError:
        return 0, 0, 0.0
    try:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return 0, 0, 0.0
    # One odd file must cost one book its position, not stop the whole scan.
    pos = state.get("pos") if isinstance(state, dict) else None
    if not isinstance(pos, dict):
        return 0, 0, 0.0
    # Bounded because the value goes into an SQLite integer column.
    chapter = min(max(0, _whole(pos.get("ch"))), 10 ** 6)
    try:
        pct = int(round(float(pos.get("pct") or 0)))
    except (TypeError, ValueError, OverflowError):
        pct = 0
    return chapter, max(0, min(100, pct)), mtime


class LibraryIndex:
    """Incremental index over the library directories."""

    def __init__(self, db_path: str, dirs: list, tts_db: str | None = None):
        self.db_path = db_path
        self.dirs = dirs
        self.tts_db = tts_db
        self._lock = threading.Lock()
        self._connect_lock = threading.Lock()
        #: Searches this process started: query -> fingerprint of the library.
        self._searches: dict[str, str] = {}
        self._db: sqlite3.Connection | None = None
        self._scanning = False
        self._scan_lock = threading.Lock()
        self._last_scan: float = 0.0
        self._scan_error: str | None = None
        self._audio_cache: tuple[float, dict] = (0.0, {})

    # -- connection ---------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        with self._connect_lock:  # two first requests must share one connection
            return self._db if self._db is not None else self._open()

    def _open(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        db = sqlite3.connect(self.db_path, timeout=_DB_TIMEOUT, check_same_thread=False)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.executescript(_DB_SQL)
            marker = db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
            if marker is None or marker[0] != _DB_SCHEMA:
                # A schema bump rebuilds from the files: the index holds no data
                # that is not derivable from disk.
                db.executescript(
                    "DELETE FROM file; DELETE FROM chapter; DELETE FROM search_result;"
                    " DELETE FROM search_job;"
                )
                db.execute(
                    "INSERT INTO meta(key, value) VALUES('schema', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (_DB_SCHEMA,),
                )
                db.commit()
        except sqlite3.Error:
            db.close()
            raise
        self._db = db
        return db

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                try:
                    self._db.close()
                finally:
                    self._db = None

    # -- scan ---------------------------------------------------------
    def _discover(self) -> list[dict]:
        found = []
        for directory in self.dirs or []:
            if not os.path.isdir(directory):
                continue
            for entry in sorted(os.scandir(directory), key=lambda item: item.name):
                if not entry.name.lower().endswith(".epub") or not entry.is_file():
                    continue
                try:
                    stat = entry.stat()
                except OSError:
                    continue
                found.append({
                    "path": os.path.abspath(entry.path),
                    "name": entry.name,
                    "dir": directory,
                    "size": int(stat.st_size),
                    "mtime_ns": int(stat.st_mtime_ns),
                    "created_at": stat.st_ctime,
                    "modified_at": stat.st_mtime,
                })
        return found

    def _audio_totals(self) -> dict:
        """Cached ``{basename: (chapters, bytes)}`` from the TTS manifest."""
        now = time.time()
        stamp, cached = self._audio_cache
        if cached and (now - stamp) < _AUDIO_TTL:
            return cached
        totals: dict[str, tuple[int, int]] = {}
        if self.tts_db and os.path.exists(self.tts_db):
            try:
                db = sqlite3.connect(f"file:{self.tts_db}?mode=ro", uri=True, timeout=5.0)
                try:
                    rows = db.execute(
                        "SELECT book, COUNT(ch), SUM(bytes) FROM chapter GROUP BY book"
                    ).fetchall()
                finally:
                    db.close()
                for name, count, size in rows:
                    if name:
                        totals[str(name)] = (int(count or 0), int(size or 0))
            except sqlite3.Error:
                totals = {}
        self._audio_cache = (now, totals)
        return totals

    def scan(self, force: bool = False) -> dict:
        """One incremental pass. Returns ``{"files", "changed", "seconds"}``.

        EPUBs are parsed without ``_lock``: a cold scan takes half a minute, and
        every library request needs that lock for its own short query.
        ``_scan_lock`` already keeps two scans apart.
        """
        if not self._scan_lock.acquire(blocking=False):
            return {"busy": True, "files": 0, "changed": 0, "seconds": 0.0}
        started = time.time()
        self._scanning = True
        try:
            db = self._connect()
            found = self._discover()
            with self._lock:
                known = {
                    row["path"]: row
                    for row in db.execute("SELECT * FROM file").fetchall()
                }
            rows, changed = self._scan_rows(found, known, force, started)
            self._apply_translation_status(rows)
            self._assign_groups(rows)
            with self._lock:
                self._store_rows(db, rows, known, started)
            self._last_scan = started
            self._scan_error = None
            return {"busy": False, "files": len(found), "changed": changed,
                    "seconds": round(time.time() - started, 2)}
        except Exception as exc:  # noqa: BLE001 - a scan failure must not 500 the page
            self._scan_error = str(exc)
            return {"busy": False, "error": str(exc), "files": 0, "changed": 0,
                    "seconds": round(time.time() - started, 2)}
        finally:
            self._scanning = False
            self._scan_lock.release()

    def _scan_rows(self, found: list[dict], known: dict, force: bool,
                   started: float) -> tuple[dict[str, dict], int]:
        """One row per file, re-parsing only the EPUBs that changed."""
        audio = self._audio_totals()
        changed = 0
        rows: dict[str, dict] = {}
        for item in found:
            previous = known.get(item["path"])
            row = dict(previous) if previous else {}
            row.update(item)
            if (previous is None or force or previous["size"] != item["size"]
                    or previous["mtime_ns"] != item["mtime_ns"]):
                changed += 1
                row["content_key"] = _content_key(item["path"], item["size"])
                facts = book_store.epub_facts(item["path"])
                for key in ("title", "author", "language", "chapters"):
                    row[key] = facts.get(key)
                row["scanned_at"] = started
            # Recomputed on every pass: carried over from the previous row, a
            # deleted checkpoint would leave the book "partial" forever.
            row["kind"] = "source"
            row["status"] = "untranslated"
            row["source_path"] = None
            row["last_chapter"] = 0
            row["total_chapter"] = row.get("chapters") or 0
            row["pct"] = 0
            chapter, pct, read_at = _reader_position(item["path"])
            row["pos_chapter"] = chapter
            # The reader only stores a chapter, not a percentage: derive one so
            # "đọc tiếp" can show how far into the book it is.
            if not pct and chapter and row.get("chapters"):
                pct = max(1, min(100, round(chapter * 100 / int(row["chapters"]))))
            row["pos_pct"] = pct
            row["pos_at"] = read_at
            row["audio_chapters"], row["audio_bytes"] = audio.get(item["name"], (0, 0))
            rows[item["path"]] = row
        return rows, changed

    @staticmethod
    def _apply_translation_status(rows: dict[str, dict]) -> None:
        """Mark translation outputs from checkpoints, job records and names."""
        # Checkpoints: the file that owns one is the translation output, and its
        # `input` names the source. Cheap JSON reads only.
        done_outputs = book_store._job_done_outputs()
        for row in rows.values():
            own = book_store._normalize_path(row["path"])
            checkpoint = book_store._read_checkpoint(row["path"] + ".checkpoint.json")
            if checkpoint and book_store._normalize_path(checkpoint.get("output")) == own:
                row["kind"] = "translated"
                row["source_path"] = checkpoint.get("input")
                row["status"] = "done" if book_store._is_done(checkpoint) else "partial"
                row["last_chapter"] = _whole(checkpoint.get("last_completed_chapter"))
                row["total_chapter"] = _whole(
                    checkpoint.get("to_chapter") or row.get("chapters"))
                if row["total_chapter"]:
                    row["pct"] = min(
                        100, round(row["last_chapter"] * 100 / row["total_chapter"]))
            if own in done_outputs:
                row["kind"] = "translated"
                row["status"] = "done"
            if row["kind"] == "source" and book_store.is_translation_output(row["path"]):
                row["kind"] = "assumed"
                row["status"] = "assumed"

    @staticmethod
    def _assign_groups(rows: dict[str, dict]) -> None:
        """Reuse the union-find over job/checkpoint links so a source and its
        renamed output share one card."""
        entries = [
            {
                "abs": book_store._normalize_path(row["path"]),
                "path": row["path"],
                "name": row["name"],
                "base_name": book_store._strip_translation_marker(row["name"]),
                "source_path": row["source_path"],
                "translations": [],
            }
            for row in rows.values()
        ]
        alias = book_store._alias_map(entries)
        for entry in entries:
            rows[entry["path"]]["group_key"] = alias.get(
                entry["base_name"], entry["base_name"])

    def _store_rows(self, db: sqlite3.Connection, rows: dict[str, dict],
                    known: dict, started: float) -> None:
        """Write one scan in a single transaction (caller holds ``_lock``)."""
        for row in rows.values():
            db.execute(
                """INSERT INTO file(path, name, dir, size, mtime_ns, content_key,
                        title, author, language, chapters, source_path, kind, status,
                        last_chapter, total_chapter, pct, audio_chapters, audio_bytes,
                        pos_chapter, pos_pct, pos_at, group_key, created_at,
                        modified_at, scanned_at)
                   VALUES(:path, :name, :dir, :size, :mtime_ns, :content_key,
                        :title, :author, :language, :chapters, :source_path, :kind, :status,
                        :last_chapter, :total_chapter, :pct, :audio_chapters, :audio_bytes,
                        :pos_chapter, :pos_pct, :pos_at, :group_key, :created_at,
                        :modified_at, :scanned_at)
                   ON CONFLICT(path) DO UPDATE SET
                        name=excluded.name, dir=excluded.dir, size=excluded.size,
                        mtime_ns=excluded.mtime_ns, content_key=excluded.content_key,
                        title=excluded.title, author=excluded.author,
                        language=excluded.language, chapters=excluded.chapters,
                        source_path=excluded.source_path, kind=excluded.kind,
                        status=excluded.status, last_chapter=excluded.last_chapter,
                        total_chapter=excluded.total_chapter, pct=excluded.pct,
                        audio_chapters=excluded.audio_chapters,
                        audio_bytes=excluded.audio_bytes,
                        pos_chapter=excluded.pos_chapter, pos_pct=excluded.pos_pct,
                        pos_at=excluded.pos_at, group_key=excluded.group_key,
                        created_at=excluded.created_at,
                        modified_at=excluded.modified_at,
                        scanned_at=excluded.scanned_at""",
                {
                    "path": row["path"],
                    "name": row["name"],
                    "dir": row["dir"],
                    "size": row.get("size"),
                    "mtime_ns": row.get("mtime_ns"),
                    "content_key": row.get("content_key") or "",
                    "title": row.get("title"),
                    "author": row.get("author"),
                    "language": row.get("language"),
                    "chapters": row.get("chapters"),
                    "source_path": row.get("source_path"),
                    "kind": row.get("kind") or "source",
                    "status": row.get("status") or "untranslated",
                    "last_chapter": row.get("last_chapter") or 0,
                    "total_chapter": row.get("total_chapter") or 0,
                    "pct": row.get("pct") or 0,
                    "audio_chapters": row.get("audio_chapters") or 0,
                    "audio_bytes": row.get("audio_bytes") or 0,
                    "pos_chapter": row.get("pos_chapter") or 0,
                    "pos_pct": row.get("pos_pct") or 0,
                    "pos_at": row.get("pos_at") or 0.0,
                    "group_key": row.get("group_key") or row["name"],
                    "created_at": row.get("created_at"),
                    "modified_at": row.get("modified_at"),
                    "scanned_at": row.get("scanned_at") or started,
                },
            )
        for path in set(known) - set(rows):
            db.execute("DELETE FROM file WHERE path=?", (path,))
        self._move_collection_books(db, rows, known)
        db.execute(
            "INSERT INTO meta(key, value) VALUES('scanned_at', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(started),),
        )
        db.commit()

    @staticmethod
    def _move_collection_books(db: sqlite3.Connection, rows: dict[str, dict],
                               known: dict) -> None:
        """Keep a book in its collections when its card gets another id.

        The id is derived from the group name, which changes when a translation
        with a different file name is linked or a file is renamed. Collections
        are the one thing here that no file on disk can rebuild.
        """
        by_content: dict[str, str] = {}
        for row in rows.values():
            if row.get("content_key"):
                by_content[row["content_key"]] = row["group_key"]
        alive = {row["group_key"] for row in rows.values()}
        for path, old in known.items():
            old_group = old["group_key"]
            if not old_group or old_group in alive:
                continue
            new_group = (rows[path]["group_key"] if path in rows
                         else by_content.get(old["content_key"] or ""))
            if new_group:
                db.execute(
                    "INSERT OR IGNORE INTO collection_book(collection_id, book_key, added_at)"
                    " SELECT collection_id, ?, added_at FROM collection_book WHERE book_key=?",
                    (book_key_for(new_group), book_key_for(old_group)),
                )
        # Old ids go only once the book is reachable under the new one; a file
        # that merely disappeared may come back.
        for path, old in known.items():
            old_group = old["group_key"]
            if old_group and old_group not in alive and (
                    path in rows or by_content.get(old["content_key"] or "")):
                db.execute("DELETE FROM collection_book WHERE book_key=?",
                           (book_key_for(old_group),))

    def maybe_refresh(self, min_interval: float = 15.0) -> bool:
        """Re-scan at most every ``min_interval`` seconds.

        Reading positions come from the reader sidecars, and they change while
        the server runs — including from another device. A pass over unchanged
        files is a handful of ``stat`` calls, so the list can afford one every
        few seconds; the alternative was a book showing the chapter it had when
        the server started.
        """
        if self._scanning or (time.time() - self._last_scan) < min_interval:
            return False
        self.refresh_async()
        return True

    def refresh_async(self) -> dict:
        """Scan in the background; the caller returns immediately."""
        if self._scanning:
            return {"started": False, "state": "scanning"}
        thread = threading.Thread(target=self.scan, name="library-scan", daemon=True)
        thread.start()
        return {"started": True, "state": "scanning"}

    def status(self) -> dict:
        return {
            "scanning": self._scanning,
            "scanned_at": self._last_scan,
            "error": self._scan_error,
        }

    # -- read ---------------------------------------------------------
    def _rows(self) -> list[dict]:
        db = self._connect()
        with self._lock:
            return [dict(row) for row in db.execute("SELECT * FROM file").fetchall()]

    def groups(self) -> list[dict]:
        """Group file rows into library cards (source + its translations)."""
        rows_all = self._rows()
        by_group: dict[str, list[dict]] = {}
        for row in rows_all:
            by_group.setdefault(row.get("group_key") or row["name"], []).append(row)
        # Same bytes under two names = the same book saved twice. The counts are
        # global, so a copy shows up on *both* cards instead of only when both
        # files happen to be grouped already (their names differ, so they are
        # not).
        copies: dict[str, int] = {}
        for row in rows_all:
            key = row.get("content_key")
            if key:
                copies[key] = copies.get(key, 0) + 1

        cards = []
        for group_key, rows in by_group.items():
            kind_order = {"source": 0, "translated": 1, "assumed": 2}
            rows.sort(key=lambda row: (kind_order.get(row["kind"], 3), row["name"]))
            source = next((row for row in rows if row["kind"] == "source"), None)
            translations = [row for row in rows if row["kind"] != "source"]
            title = (source or {}).get("title")
            if not title:
                title = next((row["title"] for row in rows if row.get("title")), None)
            statuses = {row["status"] for row in translations}
            rank = next((s for s in ("done", "partial", "assumed") if s in statuses), "untranslated")
            best_translation = None
            if translations:
                best_translation = sorted(
                    translations,
                    key=lambda row: (row["kind"] != "translated", -int(row.get("last_chapter") or 0)),
                )[0]
            audio_chapters = sum(int(row.get("audio_chapters") or 0) for row in rows)
            audio_bytes = sum(int(row.get("audio_bytes") or 0) for row in rows)
            # Card-level position = the most recently read file *of this card*.
            # It is only a summary (dashboard shelf, sorting). A card whose
            # version picker says "bản gốc" must never resume at the chapter the
            # translation stopped at, so the entry payload carries its own
            # position (`entry_payload` → "read") and the UI uses that one.
            read_row = max(
                (row for row in rows if (row.get("pos_chapter") or 0) > 0),
                key=lambda row: float(row.get("pos_at") or 0),
                default=None,
            )
            card_keys = [row["content_key"] for row in rows if row.get("content_key")]
            duplicate_key = next((key for key in card_keys if copies.get(key, 0) > 1), None)
            cards.append({
                "book_id": book_key_for(group_key),
                "group_key": group_key,
                "title": title or group_key,
                "base_name": group_key,
                "rank": rank,
                "source": source,
                "translations": translations,
                "entries": rows,
                "best": best_translation or source or rows[0],
                "audio": {"chapters": audio_chapters, "bytes": audio_bytes},
                "read": ({"chapter": read_row["pos_chapter"], "pct": read_row["pos_pct"],
                          "at": read_row["pos_at"], "path": read_row["path"]}
                         if read_row else None),
                "duplicate_of": duplicate_key,
            })
        return cards

    @staticmethod
    def entry_payload(row: dict | None) -> dict | None:
        if not row:
            return None
        chapters = row.get("chapters")
        progress = None
        if row["status"] == "partial" and row.get("last_chapter"):
            progress = {
                "chapter": int(row["last_chapter"]),
                "total": int(row.get("total_chapter") or 0),
                "pct": int(row.get("pct") or 0),
            }
        pos_chapter = int(row.get("pos_chapter") or 0)
        return {
            "name": row["name"],
            "path": row["path"],
            # Per-file position: this is what "Đọc tiếp chương N" must follow.
            "read": ({"chapter": pos_chapter,
                      "pct": int(row.get("pos_pct") or 0),
                      "at": float(row.get("pos_at") or 0)}
                     if pos_chapter > 0 else None),
            "size_mb": round((row.get("size") or 0) / (1024 * 1024), 2),
            "kind": row["kind"],
            "status": row["status"],
            "chapters": chapters,
            "progress": progress,
            "created_at": row.get("created_at"),
            "modified_at": row.get("modified_at"),
            "meta": {"title": row.get("title") or "", "author": row.get("author") or "",
                     "language": row.get("language") or ""},
            "audio": {"chapters": int(row.get("audio_chapters") or 0),
                      "bytes": int(row.get("audio_bytes") or 0)},
        }

    def empty(self) -> bool:
        db = self._connect()
        with self._lock:
            return db.execute("SELECT COUNT(*) FROM file").fetchone()[0] == 0

    def query(self, *, q: str = "", status: str = "", language: str = "",
              has_audio: bool = False, collection: int | None = None,
              sort: str = "added", page: int = 1, per_page: int = 24,
              book_id: str = "") -> dict:
        cards = self.groups()
        if book_id:
            cards = [card for card in cards if card["book_id"] == book_id]

        if collection is not None:
            db = self._connect()
            with self._lock:
                keys = {row[0] for row in db.execute(
                    "SELECT book_key FROM collection_book WHERE collection_id=?",
                    (int(collection),),
                ).fetchall()}
            cards = [card for card in cards if card["book_id"] in keys]

        needle = (q or "").strip().casefold()
        if needle:
            def matches(card: dict) -> bool:
                haystack = " ".join(filter(None, [
                    card["title"], card["group_key"],
                    *[row["name"] for row in card["entries"]],
                    *[row.get("author") or "" for row in card["entries"]],
                ])).casefold()
                return needle in haystack
            cards = [card for card in cards if matches(card)]

        def status_ok(card: dict, wanted: str) -> bool:
            # Same bucketing as the facet counts, so a pill never promises rows
            # the list will not show.
            return not wanted or card["rank"] == wanted

        facets_source = [card for card in cards if language_ok(card, language) and audio_ok(card, has_audio)]
        # One card, one bucket: the pill counts add up to "all", which is what a
        # row of filters promises. A card is ranked by its best translation, so
        # a book that is both untranslated and done counts as done.
        facets = {"all": len(facets_source), "audio": 0}
        for key in ("done", "partial", "assumed", "untranslated"):
            facets[key] = sum(1 for card in facets_source if card["rank"] == key)
        facets["audio"] = sum(1 for card in facets_source if card["audio"]["chapters"] > 0)
        cards = [card for card in cards if language_ok(card, language) and audio_ok(card, has_audio)]
        cards = [card for card in cards if status_ok(card, status)]

        cards.sort(key=lambda card: _sort_key(card, sort))
        total = len(cards)
        per_page = max(1, min(int(per_page or 24), 200))
        page = max(1, int(page or 1))
        start = (page - 1) * per_page
        window = cards[start:start + per_page]

        return {
            "items": [self._card_payload(card) for card in window],
            "total": total,
            "scanning": self._scanning,
            "page": page,
            "per_page": per_page,
            "pages": max(1, (total + per_page - 1) // per_page),
            "facets": facets,
            "stats": self.stats(),
        }

    def _card_payload(self, card: dict) -> dict:
        return {
            "book_id": card["book_id"],
            "base_name": card["base_name"],
            "title": card["title"],
            "rank": card["rank"],
            "source": self.entry_payload(card["source"]),
            "translations": [self.entry_payload(row) for row in card["translations"]],
            "entries": [self.entry_payload(row) for row in card["entries"]],
            "preferred": self.entry_payload(card["best"]),
            "audio": card["audio"],
            "read": card["read"],
            "duplicate": bool(card["duplicate_of"]),
        }

    def stats(self) -> dict:
        cards = self.groups()
        counts = {key: 0 for key in _RANK_ORDER}
        for card in cards:
            counts[card["rank"]] = counts.get(card["rank"], 0) + 1
        counts["total"] = len(cards)
        counts["files"] = sum(len(card["entries"]) for card in cards)
        counts["audio"] = sum(1 for card in cards if card["audio"]["chapters"] > 0)
        return counts

    def continue_reading(self, limit: int = 6) -> list[dict]:
        """Cards whose reader sidecar has a position, most recent first."""
        cards = [card for card in self.groups() if card.get("read")]
        cards.sort(key=lambda card: float(card["read"]["at"]), reverse=True)
        return [self._card_payload(card) for card in cards[:max(1, limit)]]

    # -- one book -----------------------------------------------------
    def detail(self, book_id: str) -> dict | None:
        card = next((c for c in self.groups() if c["book_id"] == book_id), None)
        if card is None:
            return None
        db = self._connect()
        chapters = []
        audio_by_chapter: dict[int, dict] = {}
        if self.tts_db and os.path.exists(self.tts_db) and card["best"]:
            try:
                link = sqlite3.connect(f"file:{self.tts_db}?mode=ro", uri=True, timeout=5.0)
                try:
                    rows = link.execute(
                        "SELECT ch, pieces, bytes FROM chapter WHERE book=?",
                        (card["best"]["name"],),
                    ).fetchall()
                finally:
                    link.close()
                for ch, pieces, size in rows:
                    audio_by_chapter[int(ch)] = {"pieces": int(pieces or 0), "bytes": int(size or 0)}
            except sqlite3.Error:
                audio_by_chapter = {}

        with self._lock:
            stored = db.execute(
                "SELECT n, title, chars FROM chapter WHERE book_key=? ORDER BY n",
                (book_id,),
            ).fetchall()
        chapters = [{"n": int(row[0]), "title": row[1] or "", "chars": int(row[2] or 0),
                     "audio": audio_by_chapter.get(int(row[0]))} for row in stored]

        return {
            "book_id": card["book_id"],
            "title": card["title"],
            "base_name": card["base_name"],
            "rank": card["rank"],
            "entries": [self.entry_payload(row) for row in card["entries"]],
            "chapters": chapters,
            "audio": card["audio"],
            "read": card["read"],
            "jobs": self._jobs_of(card)[:20],
        }

    @staticmethod
    def _jobs_of(card: dict) -> list[dict]:
        """Job records that read or wrote a file of this card, newest first."""
        paths = {book_store._normalize_path(row["path"]) for row in card["entries"]}
        jobs: dict[str, dict] = {}
        for path in book_store._job_files():
            meta = book_store._load_job(path) or {}
            params = meta.get("params") or {}
            if book_store._normalize_path(params.get("output")) not in paths and \
                    book_store._normalize_path(params.get("input")) not in paths:
                continue
            progress = meta.get("progress") or {}
            job_id = str(meta.get("id") or os.path.splitext(os.path.basename(path))[0])
            # The current folder is listed first; the legacy one holds old copies.
            jobs.setdefault(job_id, {
                "id": job_id,
                "status": meta.get("status"),
                "created_at": meta.get("created_at"),
                "from_chapter": params.get("from_chapter"),
                "to_chapter": params.get("to_chapter"),
                "last_completed": progress.get("last_completed"),
                "total_chapters": progress.get("total_chapters"),
                "engine": params.get("engine"),
                "model": params.get("model"),
                "error": meta.get("error"),
            })
        return sorted(jobs.values(), key=lambda job: job["created_at"] or 0, reverse=True)

    def ensure_chapters(self, book_id: str) -> int:
        """Bring the ``chapter`` rows of one card up to date (the drawer's list).

        The rows are stamped with the file they came from, so a re-translated
        chapter title or a card whose best file changed is read again.
        """
        card = next((c for c in self.groups() if c["book_id"] == book_id), None)
        if card is None or not card["best"]:
            return 0
        db = self._connect()
        best = card["best"]
        stamp_key = f"chapters:{book_id}"
        stamp = f"{best['path']}|{best['size']}|{best['mtime_ns']}"
        with self._lock:
            existing = db.execute(
                "SELECT COUNT(*) FROM chapter WHERE book_key=?", (book_id,)
            ).fetchone()[0]
            seen = db.execute("SELECT value FROM meta WHERE key=?", (stamp_key,)).fetchone()
            if existing and seen and seen[0] == stamp:
                return int(existing)
        try:
            doc = reader.load_book(card["best"]["path"])
        except Exception:  # noqa: BLE001 - a broken EPUB stays unchaptered
            return 0
        rows = [(book_id, int(ch["n"]), ch.get("title") or "", int(ch.get("chars") or 0))
                for ch in doc.chapters]
        with self._lock:
            db.execute("DELETE FROM chapter WHERE book_key=?", (book_id,))
            db.executemany(
                "INSERT OR REPLACE INTO chapter(book_key, n, title, chars) VALUES(?,?,?,?)",
                rows,
            )
            db.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (stamp_key, stamp),
            )
            db.commit()
        return len(rows)

    # -- collections ---------------------------------------------------
    def collections(self) -> list[dict]:
        db = self._connect()
        with self._lock:
            rows = db.execute(
                "SELECT c.id, c.name, COUNT(cb.book_key) FROM collection c "
                "LEFT JOIN collection_book cb ON cb.collection_id = c.id "
                "GROUP BY c.id ORDER BY c.name"
            ).fetchall()
        return [{"id": int(row[0]), "name": row[1], "count": int(row[2] or 0)} for row in rows]

    def create_collection(self, name: str) -> dict:
        name = (name or "").strip()
        if not name:
            raise ValueError("name is required")
        db = self._connect()
        with self._lock:
            try:
                db.execute(
                    "INSERT INTO collection(name, created_at) VALUES(?, ?)",
                    (name, time.time()),
                )
                db.commit()
            except sqlite3.IntegrityError:
                pass
            row = db.execute("SELECT id FROM collection WHERE name=?", (name,)).fetchone()
        return {"id": int(row[0]), "name": name}

    def delete_collection(self, collection_id: int) -> None:
        db = self._connect()
        with self._lock:
            db.execute("DELETE FROM collection_book WHERE collection_id=?", (int(collection_id),))
            db.execute("DELETE FROM collection WHERE id=?", (int(collection_id),))
            db.commit()

    def set_collection_books(self, collection_id: int, book_ids: list[str], add: bool = True) -> int:
        db = self._connect()
        changed = 0
        with self._lock:
            for book_id in book_ids or []:
                if add:
                    db.execute(
                        "INSERT OR REPLACE INTO collection_book(collection_id, book_key, added_at)"
                        " VALUES(?,?,?)",
                        (int(collection_id), str(book_id), time.time()),
                    )
                else:
                    db.execute(
                        "DELETE FROM collection_book WHERE collection_id=? AND book_key=?",
                        (int(collection_id), str(book_id)),
                    )
                changed += 1
            db.commit()
        return changed

    # -- cross-book search ---------------------------------------------
    def _library_fingerprint(self) -> str:
        """Changes whenever an indexed file is added, removed or rewritten."""
        digest = hashlib.sha1()
        for row in sorted(self._rows(), key=lambda row: row["path"]):
            digest.update(f"{row['path']}|{row['size']}|{row['mtime_ns']}\n".encode("utf-8"))
        return digest.hexdigest()

    def search_needed(self, query: str) -> bool:
        """True when ``query`` has no answer for the library as it is now.

        Only searches started by this process count: a row left at "running" by
        a server that was stopped has no thread behind it. A finished answer is
        kept for ``_SEARCH_FRESH_SECS`` even if a file changed, otherwise a
        running translation would restart the scan on every poll.
        """
        with self._lock:
            started_for = self._searches.get(query)
        if started_for is None:
            return True
        db = self._connect()
        with self._lock:
            job = db.execute(
                "SELECT state, finished_at FROM search_job WHERE query=?", (query,)
            ).fetchone()
        if job is None:
            return True
        if job[0] == "running" or time.time() - float(job[1] or 0) < _SEARCH_FRESH_SECS:
            return False
        return started_for != self._library_fingerprint()

    def search_start(self, query: str, limit_books: int = 0) -> dict:
        query = (query or "").strip()
        if not query:
            raise ValueError("q is required")
        db = self._connect()
        cards = [card for card in self.groups() if card["best"]]
        if limit_books:
            cards = cards[:int(limit_books)]
        fingerprint = self._library_fingerprint()
        with self._lock:
            running = db.execute(
                "SELECT total FROM search_job WHERE query=? AND state='running'", (query,)
            ).fetchone()
            if running and query in self._searches:  # another request got here first
                return {"query": query, "state": "running", "total": int(running[0] or 0)}
            self._searches[query] = fingerprint
            db.execute(
                "INSERT INTO search_job(query, state, scanned, total, hits, started_at)"
                " VALUES(?,?,?,?,?,?) ON CONFLICT(query) DO UPDATE SET"
                " state='running', scanned=0, total=excluded.total, hits=0, error=NULL,"
                " started_at=excluded.started_at",
                (query, "running", 0, len(cards), 0, time.time()),
            )
            db.execute("DELETE FROM search_result WHERE query=?", (query,))
            db.commit()
        thread = threading.Thread(
            target=self._search_run, args=(query, cards), name="library-search", daemon=True
        )
        thread.start()
        return {"query": query, "state": "running", "total": len(cards)}

    def _search_run(self, query: str, cards: list[dict]) -> None:
        db = self._connect()
        hits = 0
        scanned = 0
        try:
            for card in cards:
                try:
                    doc = reader.load_book(card["best"]["path"])
                    # Unlimited: the old 50-hit cap stopped the scan early, so
                    # every chapter after the 50th match was reported as "no
                    # result" and the counts were wrong.
                    result = reader.search_book(doc, query)
                except Exception:  # noqa: BLE001 - one broken book must not stop the scan
                    scanned += 1
                    continue
                for chapter in result.get("chapters") or []:
                    snippet = (chapter.get("hits") or [{}])[0].get("snip") or ""
                    with self._lock:
                        db.execute(
                            "INSERT OR REPLACE INTO search_result(query, book_key, n, title, snippet, hits, at)"
                            " VALUES(?,?,?,?,?,?,?)",
                            (query, card["book_id"], int(chapter["n"]),
                             chapter.get("title") or "", snippet,
                             int(chapter.get("count") or 0), time.time()),
                        )
                    hits += int(chapter.get("count") or 0)
                scanned += 1
                with self._lock:
                    db.execute(
                        "UPDATE search_job SET scanned=?, hits=? WHERE query=?",
                        (scanned, hits, query),
                    )
                    db.commit()
        finally:
            with self._lock:
                db.execute(
                    "UPDATE search_job SET state='done', scanned=?, hits=?, finished_at=? WHERE query=?",
                    (scanned, hits, time.time(), query),
                )
                db.commit()

    def search_state(self, query: str) -> dict:
        db = self._connect()
        with self._lock:
            job = db.execute(
                "SELECT state, scanned, total, hits, error FROM search_job WHERE query=?",
                (query,),
            ).fetchone()
            rows = db.execute(
                "SELECT book_key, n, title, snippet, hits FROM search_result"
                " WHERE query=? ORDER BY hits DESC, book_key, n LIMIT 200",
                (query,),
            ).fetchall()
        cards = self.groups()
        titles = {card["book_id"]: card["title"] for card in cards}
        paths = {
            card["book_id"]: (card["best"] or {}).get("path") or ""
            for card in cards
        }
        return {
            "query": query,
            "state": job[0] if job else "unknown",
            "scanned": int(job[1] or 0) if job else 0,
            "total": int(job[2] or 0) if job else 0,
            "hits": int(job[3] or 0) if job else 0,
            "error": job[4] if job else None,
            "results": [
                {
                    "book_id": row[0],
                    "path": paths.get(row[0], ""),
                    "title": titles.get(row[0], ""),
                    "chapter": int(row[1]),
                    "chapter_title": row[2] or "",
                    "snippet": row[3] or "",
                    "hits": int(row[4] or 0),
                }
                for row in rows
            ],
        }


def language_ok(card: dict, wanted: str) -> bool:
    if not wanted:
        return True
    return any((row.get("language") or "").lower().startswith(wanted.lower())
               for row in card["entries"])


def audio_ok(card: dict, has_audio: bool) -> bool:
    return not has_audio or card["audio"]["chapters"] > 0


def _sort_key(card: dict, sort: str):
    title = (card["title"] or "").casefold()
    if sort == "name":
        return (title,)
    if sort == "chapters":
        return (-max((int(row.get("chapters") or 0) for row in card["entries"]), default=0), title)
    if sort == "progress":
        return (-int((card["read"] or {}).get("pct") or 0), title)
    if sort == "edited":
        return (-max((float(row.get("modified_at") or 0) for row in card["entries"]), default=0.0), title)
    if sort == "read":
        return (-float((card["read"] or {}).get("at") or 0), title)
    return (-max((float(row.get("created_at") or row.get("modified_at") or 0)
                  for row in card["entries"]), default=0.0), title)
