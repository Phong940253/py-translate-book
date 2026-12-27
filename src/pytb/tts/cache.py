"""The read-aloud disk cache: one bundle per (book, voice, chapter).

Audio stays byte-range addressable on disk (cache/tts/<xx>/<sha1>.mp3 +
.json); the SQLite manifest only answers "is the bundle there?" so lookups,
deletes and listings never walk the 20 GB store."""
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import struct
import threading
import time

from ..epub_utils import replace_with_retry
from .split import (
    MAX_TEXT,
    _CHUNK_CHARS,
    _SAMPLE_RATE,
    _suspects_extra_copy,
    split_for_tts_seg,
)


_CACHE_VER = "v4"

# A line the Vietnamese voice can pronounce: it has letters or digits that are
# not Han. Untranslated leftovers ("“攒劲的？”") render to silence, so they are
# never bundled and must not count as "missing" — one such line used to keep a
# whole chapter off the continuous path, and the sentence-by-sentence fallback
# with a network gap between every sentence is what a listener hears as "this
# chapter is much slower".
_HAN_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")


def _is_readable(text: str) -> bool:
    """True when ``text`` has something this voice can speak."""
    return any(char.isalnum() for char in _HAN_RE.sub("", text or ""))

_CACHE_SUBDIR = 2

_AUDIO_EXT = ".mp3"

_INDEX_EXT = ".json"

_DB_NAME = "cache.sqlite3"

_DB_SCHEMA = 1

_DB_TIMEOUT = 10.0

# MP3 compression level for one paragraph piece (0 = best quality).
_PIECE_LEVEL = 0.0
_BUNDLE_TTL = 10.0

_DB_SQL = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS chapter(
    id      INTEGER PRIMARY KEY,
    book    TEXT NOT NULL,
    voice   TEXT NOT NULL,
    ch      INTEGER NOT NULL,
    ver     TEXT NOT NULL,
    audio   TEXT NOT NULL,
    bytes   INTEGER NOT NULL DEFAULT 0,
    pieces  INTEGER NOT NULL DEFAULT 0,
    sr      REAL NOT NULL,
    mtime   REAL NOT NULL,
    UNIQUE(book, voice, ch, ver)
);
CREATE TABLE IF NOT EXISTS para(
    voice TEXT NOT NULL,
    hash  TEXT NOT NULL,
    chap  INTEGER NOT NULL,
    off   INTEGER NOT NULL,
    len   INTEGER NOT NULL,
    parts BLOB,
    ok    INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(voice, hash)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS para_chap ON para(chap);
CREATE TABLE IF NOT EXISTS total(
    id    INTEGER PRIMARY KEY CHECK(id = 1),
    files INTEGER NOT NULL DEFAULT 0,
    bytes INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO total(id, files, bytes) VALUES(1, 0, 0);
"""

#: SQLite conditions that say nothing about the file's content. They share the
#: ``DatabaseError`` base with real corruption, and dropping the manifest for a
#: lock deleted it under the process that held the lock.
_TRANSIENT_DB = ("locked", "busy", "unable to open", "disk", "readonly", "full")


def _is_transient(exc: sqlite3.Error) -> bool:
    text = str(exc).lower()
    return (isinstance(exc, sqlite3.OperationalError)
            and any(word in text for word in _TRANSIENT_DB))


def _annotate_durations(items, paths) -> bool:
    """Give every item its exact playing time, and say whether all of them got it.

    Counted from MPEG frame headers rather than from the manifest's sample
    counts, which are what the *synthesiser* wrote and can be well away from the
    MP3 that is actually served (measured on one chapter: 494 s claimed, 499 s
    of frames, and the browser guessing 426 s from the first frame's bitrate).
    The reader divides the audio position by this, so it has to be the number
    the decoder produces.
    """
    from . import mp3

    exact = True
    for item in items:
        seconds = mp3.duration_of(paths[item["file"]], item["off"], item["len"])
        if seconds > 0:
            item["dur"] = round(seconds, 3)
        else:
            exact = False
    return exact


class TTSChapterCache:
    """Chapter audio bundles on disk plus a SQLite manifest for the lookups.

    Store layout (unchanged, so playback keeps reading byte ranges):

        <root>/<xx>/<sha1>.mp3    one chapter's audio: one MP3 stream per
                                  paragraph, concatenated
        <root>/<xx>/<sha1>.json   per-chapter index, kept as the rebuild source
        <root>/cache.sqlite3      the manifest (WAL)

    The manifest is what makes the operations cheap; every query is an index
    seek instead of a scan of the store:

    =========================  ==========================================
    paragraph lookup           ``para`` primary key (voice, hash) → O(log n)
    chapter listing            ``chapter`` unique key (book, voice, ch, ver)
                               → O(log n + rows of that book)
    delete one chapter         index seek + range delete on ``para(chap)``
                               + the two unlinks → O(k + log n)
    store size                 one row of ``total`` → O(1)
    start-up                   nothing to scan → O(1) once migrated
    =========================  ==========================================

    Playback never depends on the cache: a missing row, a missing file, a torn
    read or a stale version simply reads as a miss and the paragraph is
    synthesized again. The JSON index files are still written (they are what a
    manifest rebuild reads), so a store created before the manifest existed is
    migrated on its first use — one walk, once, ever.
    """

    def __init__(self, root: str):
        self.root = root
        self._db_path = os.path.join(root, _DB_NAME)
        # One re-entrant lock for both the sqlite connection and the few file
        # operations that go with its rows (put/delete). A pre-render and live
        # playback share this object, so the writes must stay serialized.
        self._lock = threading.RLock()
        self._db = None
        self._ready = False
        self._present = {}       # audio rel path -> (exists, checked_at)

    # -- manifest ----------------------------------------------------------
    def close(self) -> None:
        """Drop the sqlite connection (tests and a cleared store)."""
        with self._lock:
            db = self._db
            self._db = None
            self._ready = False
            if db is not None:
                try:
                    db.close()
                except sqlite3.Error:
                    pass

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001 — interpreter shutdown
            pass

    def _connect_locked(self):
        if self._db is not None:
            return self._db
        try:
            os.makedirs(self.root, exist_ok=True)
        except OSError:
            pass
        db = sqlite3.connect(self._db_path, timeout=_DB_TIMEOUT,
                             check_same_thread=False)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute(f"PRAGMA busy_timeout={int(_DB_TIMEOUT * 1000)}")
            db.executescript(_DB_SQL)
            db.commit()
        except sqlite3.Error:
            db.close()      # an open handle would block replacing a bad file
            raise
        self._db = db
        return db

    def _ensure_ready_locked(self) -> None:
        """Open the manifest, migrating a pre-manifest store on first use."""
        if self._ready:
            return
        try:
            db = self._connect_locked()
            row = self._db.execute(
                "SELECT value FROM meta WHERE key = 'schema'").fetchone()
        except sqlite3.DatabaseError as exc:
            if _is_transient(exc):
                raise           # another process is busy with a healthy file
            # A torn/corrupt manifest is disposable: the bundles and their
            # JSON indexes are the truth, so rebuild from them.
            self._drop_db_locked()
            db = self._connect_locked()
            row = None
        if row is None:
            self._migrate_locked(db)
        self._ready = True

    def _drop_db_locked(self) -> None:
        db = self._db
        self._db = None
        self._ready = False
        if db is not None:
            try:
                db.close()
            except sqlite3.Error:
                pass
        for path in (self._db_path, self._db_path + "-wal",
                     self._db_path + "-shm"):
            try:
                os.remove(path)
            except OSError:
                pass

    def warm_async(self) -> None:
        """Migrate in the background so a first start never blocks on it.

        The walk over a 19 GB store costs ~17 s; the TTS engine loads for
        ~9-30 s around the same moment, so this runs behind it instead of in
        front of the first request.
        """
        def run():
            try:
                self.warm_index()
            except Exception:  # noqa: BLE001 — a cache must never break TTS
                logging.exception("TTS cache: the manifest could not be built")

        threading.Thread(target=run, name="tts-manifest", daemon=True).start()

    def _migrate_locked(self, db) -> None:
        """Build the manifest from the per-chapter JSON indexes (one walk).

        This is the only O(n) pass left in the store's life: it runs when the
        manifest does not exist yet, and writes the schema row last so an
        interrupted migration simply starts over.

        Rows are inserted with ``executemany`` after the walk (26 s → 17 s on
        the 19 GB store) and durability is off for the duration: the source of
        truth is still on disk, so a crash mid-way just repeats the walk.
        """
        chapters = []
        paras = {}
        files = 0
        total_bytes = 0
        try:
            db.execute("PRAGMA synchronous=OFF")
        except sqlite3.Error:
            pass
        try:
            for dirpath, _dirs, names in os.walk(self.root):
                for name in names:
                    path = os.path.join(dirpath, name)
                    if name.endswith(".wav"):      # leftovers from the PCM era
                        try:
                            os.remove(path)
                        except OSError:
                            pass
                        continue
                    if name == _DB_NAME or name.endswith(("-wal", "-shm")):
                        continue
                    try:
                        size = os.path.getsize(path)
                    except OSError:
                        continue
                    files += 1
                    total_bytes += size
                    if not name.endswith(_INDEX_EXT):
                        continue
                    try:
                        with open(path, encoding="utf-8") as fh:
                            doc = json.load(fh)
                    except (OSError, ValueError):
                        continue
                    if not isinstance(doc, dict) or doc.get("v") != _CACHE_VER:
                        continue
                    try:
                        self._collect_doc(path, doc, chapters, paras)
                    except (OSError, ValueError, TypeError, AttributeError):
                        continue
        except OSError:
            pass

        db.executemany(
            "INSERT OR REPLACE INTO chapter(book, voice, ch, ver, audio,"
            " bytes, pieces, sr, mtime) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            chapters)
        ids = {(book, voice, ch): row_id for (book, voice, ch, row_id)
               in db.execute("SELECT book, voice, ch, id FROM chapter")}
        db.executemany(
            "INSERT OR REPLACE INTO para(voice, hash, chap, off, len, parts,"
            " ok) VALUES(?, ?, ?, ?, ?, ?, ?)",
            [(voice, h, ids.get((book, voice, ch)), off, length, parts, ok)
             for (voice, h, book, ch, off, length, parts, ok) in paras.values()
             if ids.get((book, voice, ch)) is not None])
        db.execute("UPDATE total SET files = ?, bytes = ? WHERE id = 1",
                   (files, total_bytes))
        db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema', ?)",
                   (str(_DB_SCHEMA),))
        db.commit()
        try:
            db.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error:
            pass

    def _collect_doc(self, path: str, doc: dict, chapters: list,
                     paras: dict) -> None:
        """Queue one per-chapter index file for the migration insert."""
        base = path[:-len(_INDEX_EXT)]
        book = doc.get("book") or ""
        voice = doc.get("voice") or ""
        ch = int(doc.get("ch") or 0)
        items = doc.get("items") or {}
        try:
            audio_bytes = os.path.getsize(base + _AUDIO_EXT)
        except OSError:
            audio_bytes = 0
        chapters.append((book, voice, ch, _CACHE_VER,
                         os.path.relpath(base, self.root), audio_bytes,
                         len(items), float(doc.get("sr") or _SAMPLE_RATE),
                         time.time()))
        for h, entry in items.items():
            if not isinstance(entry, dict):
                continue
            key = (voice, h)
            ok = 1 if entry.get("ok") else 0
            known = paras.get(key)
            # A repaired copy carries "ok" and beats an older one; otherwise
            # the first bundle wins (the paragraph plays the same from either).
            if known is not None and (known[7] or not ok):
                continue
            paras[key] = (
                voice, h, book, ch,
                int(entry.get("off") or 0), int(entry.get("len") or 0),
                _pack_parts(entry.get("parts") or []), ok)

    # -- inventory ---------------------------------------------------------
    def warm_index(self) -> None:
        """Open/migrate the manifest before the first playback request."""
        with self._lock:
            self._ensure_ready_locked()

    def stats(self) -> dict:
        """File count + total bytes of the store (one row, O(1))."""
        with self._lock:
            self._ensure_ready_locked()
            row = self._db.execute(
                "SELECT files, bytes FROM total WHERE id = 1").fetchone()
        files, total = (row or (0, 0))
        return {"files": int(files or 0), "bytes": int(total or 0)}

    # -- paths -------------------------------------------------------------
    @staticmethod
    def _para_hash(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    def _base(self, voice, book: str, ch) -> str:
        h = hashlib.sha1(
            ("%s\x00%s\x00%s\x00%s"
             % (_CACHE_VER, voice or "", book or "", ch)).encode("utf-8")
        ).hexdigest()
        return os.path.join(self.root, h[:_CACHE_SUBDIR], h)

    # -- reads -------------------------------------------------------------
    def _refresh_after_miss_locked(self) -> None:
        """Kept for callers: a miss needs no rescan any more.

        The manifest is shared through SQLite (WAL), so a paragraph written by
        another process is visible to the next query without a walk — the 20 s
        index refresh and the listing TTL existed only for the file-scan
        design.
        """
        return None

    def _bundle_present_locked(self, audio_rel: str) -> bool:
        """Is the bundle's audio file still on disk? Answer cached for a bit."""
        now = time.monotonic()
        known = self._present.get(audio_rel)
        if known is not None and now - known[1] < _BUNDLE_TTL:
            return known[0]
        exists = os.path.isfile(os.path.join(self.root, audio_rel) + _AUDIO_EXT)
        if len(self._present) > 8192:        # bounded: a store has a few thousand
            self._present.clear()
        self._present[audio_rel] = (exists, now)
        return exists

    def _entry(self, voice, text: str, refresh: bool = True):
        """``(base, entry, sample_rate)`` of a cached paragraph, or None.

        One index seek on (voice, paragraph hash). ``refresh`` is accepted for
        compatibility and ignored: there is nothing to refresh.
        """
        h = self._para_hash(text)
        with self._lock:
            self._ensure_ready_locked()
            row = self._db.execute(
                "SELECT c.audio, p.off, p.len, p.parts, p.ok, c.sr"
                " FROM para AS p JOIN chapter AS c ON c.id = p.chap"
                " WHERE p.voice = ? AND p.hash = ?",
                (voice or "", h),
            ).fetchone()
            if row is None:
                return None
            audio_rel, off, length, parts, ok, sr = row
            if not self._bundle_present_locked(audio_rel):
                # The audio went away behind our back: drop the dangling row.
                self._db.execute(
                    "DELETE FROM para WHERE voice = ? AND hash = ?",
                    (voice or "", h))
                self._db.commit()
                return None
            base = os.path.join(self.root, audio_rel)
        entry = {"off": int(off or 0), "len": int(length or 0),
                 "parts": _unpack_parts(parts)}
        if ok:
            entry["ok"] = 1
        return base, entry, sr

    def _forget(self, voice, text: str) -> None:
        """Drop a bad entry so the next ``put_item`` can replace it.

        The bundle keeps its old bytes (other paragraphs still point into it);
        only the manifest row goes, so nothing serves the stale copy again."""
        with self._lock:
            self._ensure_ready_locked()
            self._db.execute("DELETE FROM para WHERE voice = ? AND hash = ?",
                             (voice or "", self._para_hash(text)))
            self._db.commit()

    @staticmethod
    def _entry_is_clean(text: str, parts, sr) -> bool:
        """Reject a legacy cache entry whose audio is longer than the text can be.

        Older pre-renders contain the free-running duplicate this module now
        avoids at synthesis time.  The guard already catches that overrun on
        live playback; applying it to the cache keeps 1.4 GB of good audio
        usable instead of invalidating the whole store with a version bump.
        Entries written after the fix carry ``ok`` and skip this check, so a
        naturally slow short take is not re-rendered on every read.
        """
        pieces = split_for_tts_seg(text)
        if len(pieces) != len(parts):
            return False
        try:
            sr = float(sr or _SAMPLE_RATE)
        except (TypeError, ValueError):
            return False
        for (_s, _e, n), (part, _ps, _pe) in zip(parts, pieces):
            try:
                seconds = float(n) / sr
            except (TypeError, ValueError, ZeroDivisionError):
                return False
            if seconds <= 0 or _suspects_extra_copy(part, seconds):
                return False
        return True

    def has_item(self, voice, text: str, pieces: int,
                 refresh: bool = True) -> bool:
        """True when the paragraph is bundled with exactly its pieces."""
        hit = self._entry(voice, text, refresh=refresh)
        if hit is None:
            return False
        _base, entry, sr = hit
        parts = entry.get("parts") or []
        # Entries written by the guarded renderer are trusted. Only legacy
        # entries (no "ok" marker) go through the duration check; otherwise a
        # slightly slow but legitimate short take would be re-rendered on
        # every read because its replacement is just as long.
        if (len(parts) != pieces
                or (not entry.get("ok")
                    and not self._entry_is_clean(text, parts, sr))):
            self._forget(voice, text)
            return False
        return True

    def get_item(self, voice, text: str, pieces: int):
        """The decoded piece waveforms of a cached paragraph, or None."""
        import numpy as np
        import soundfile as sf

        hit = self._entry(voice, text)
        if hit is None:
            return None
        base, entry, sr = hit
        parts = entry.get("parts") or []
        if len(parts) != pieces:
            return None
        if not entry.get("ok") and not self._entry_is_clean(text, parts, sr):
            self._forget(voice, text)
            return None
        try:
            off = int(entry["off"])
            length = int(entry["len"])
            with open(base + _AUDIO_EXT, "rb") as fh:
                fh.seek(off)
                payload = fh.read(length)
            if len(payload) != length:
                raise ValueError("short read")
            audio, _sr = sf.read(io.BytesIO(payload), dtype="float32")
        except Exception:  # noqa: BLE001 — torn/foreign data reads as a miss
            audio = None
        if audio is not None:
            audio = np.asarray(audio, dtype=np.float32).reshape(-1)
            out = []
            pos = 0
            for _s, _e, n in parts:
                chunk = audio[pos:pos + int(n)]
                if chunk.size == 0:      # a 0-frame WAV would stop playback
                    out = None
                    break
                out.append(chunk)
                pos += int(n)
            if out is not None:
                return out
        # Broken beyond use: forget the entry so a fresh render can append a
        # replacement segment (the stale bytes just sit unreferenced).
        self._forget(voice, text)
        return None

    # -- writes ------------------------------------------------------------
    def put_item(self, voice, book: str, ch, text: str, pieces, samples,
                 sr: float) -> bool:
        """Encode one finished paragraph as a single self-contained MP3 and
        append it (plus its manifest rows) to the chapter bundle.

        ``pieces`` are ``(part, s, e)`` triples, ``samples`` the matching
        waveforms. No-op when the paragraph is already bundled (another
        writer won the race). Never raises — any failure degrades to a later
        cache miss."""
        if not text or not book or not ch:
            return False
        pieces = list(pieces or [])
        samples = list(samples or [])
        if not pieces or len(pieces) != len(samples):
            return False
        h = self._para_hash(text)
        voice = voice or ""
        book = book or ""
        with self._lock:
            self._ensure_ready_locked()
            if self._db.execute("SELECT 1 FROM para WHERE voice = ? AND hash = ?",
                                (voice, h)).fetchone() is not None:
                return False                    # already bundled
            try:
                import numpy as np
                import soundfile as sf

                audio = np.nan_to_num(np.concatenate(
                    [np.asarray(x, dtype=np.float32).reshape(-1)
                     for x in samples]))
                if audio.size == 0:
                    return False
                buf = io.BytesIO()
                sf.write(buf, np.clip(audio, -1.0, 1.0), int(sr),
                         format="MP3", subtype="MPEG_LAYER_III",
                         compression_level=_PIECE_LEVEL)
                blob = buf.getvalue()
                if not blob:
                    return False
            except Exception:  # noqa: BLE001 — encoder hiccup → cache miss
                return False

            base = self._base(voice, book, ch)
            audio_path, index_path = base + _AUDIO_EXT, base + _INDEX_EXT
            parts_doc = [[int(s), int(e), int(np.asarray(x).size)]
                         for (_p, s, e), x in zip(pieces, samples)]
            try:
                # The web server and a job's worker both write bundles, and
                # ``self._lock`` only covers one process. SQLite's write lock
                # covers both: without it two appends recorded the same offset
                # and the JSON index lost entries.
                self._db.execute("BEGIN IMMEDIATE")
                if self._db.execute(
                        "SELECT 1 FROM para WHERE voice = ? AND hash = ?",
                        (voice, h)).fetchone() is not None:
                    self._db.rollback()
                    return False                # the other process was faster
            except sqlite3.Error:
                return False
            try:
                entry, existed_audio, index_before, index_after = _append_bundle(
                    audio_path, index_path, blob, h, parts_doc,
                    {"v": _CACHE_VER, "voice": voice, "book": book,
                     "ch": int(ch), "sr": int(sr), "items": {}})
                off = entry["off"]
            except (OSError, ValueError, TypeError):
                self._db.rollback()
                return False

            # Manifest: one transaction per paragraph.
            try:
                audio_rel = os.path.relpath(base, self.root)
                try:
                    audio_bytes = os.path.getsize(audio_path)
                except OSError:
                    audio_bytes = 0
                _upsert_chapter_locked(
                    self._db, book=book, voice=voice, ch=int(ch),
                    audio=audio_rel, audio_bytes=audio_bytes, pieces=None,
                    sr=sr,
                )
                chap = _chapter_id_locked(self._db, book, voice, int(ch))
                self._db.execute(
                    "INSERT OR REPLACE INTO para(voice, hash, chap, off, len,"
                    " parts, ok) VALUES(?, ?, ?, ?, ?, ?, 1)",
                    (voice, h, chap, off, len(blob),
                     _pack_parts(parts_doc)))
                self._db.execute(
                    "UPDATE total SET files = files + ?, bytes = bytes + ?"
                    " WHERE id = 1",
                    ((0 if existed_audio else 1) + (0 if index_before else 1),
                     len(blob) + index_after - index_before))
                self._db.commit()
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                return False
            return True

    # -- whole chapter ------------------------------------------------------
    def chapter_audio(self, book: str, voice: str, ch, texts) -> dict | None:
        """The chapter's paragraphs as one playable stream, plus its timing.

        ``texts`` are the chapter's paragraph texts in reading order. Returns
        ``None`` when the chapter has no bundle file at all, and
        ``{"missing": [...]}`` for paragraphs that are in no bundle yet — the
        reader then keeps the sentence-by-sentence stream, which needs no
        cache.

        Each item carries the *file* it lives in, because a paragraph is
        bundled under whichever chapter rendered it first (repeated lines are
        shared), and byte ranges are in append order, not reading order. The
        caller must therefore serve ``items`` in order from these ranges; see
        ``webui.tts_audio``.

        ``parts`` per paragraph are ``(s, e, samples)`` and seconds are
        ``samples / sr``. One (voice, hash) query per paragraph — index seeks,
        a few ms for a whole chapter.
        """
        pairs = [(int(i), t) for i, t in texts]
        with self._lock:
            self._ensure_ready_locked()
            row = self._db.execute(
                "SELECT audio FROM chapter"
                " WHERE book = ? AND voice = ? AND ch = ? AND ver = ?",
                (book or "", voice or "", int(ch), _CACHE_VER),
            ).fetchone()
            if row is None or not self._bundle_present_locked(row[0]):
                return None
            rows = {}
            hashes = {}
            for index, text in pairs:
                if not text:
                    continue
                hashes[index] = self._para_hash(text)
                hit = self._db.execute(
                    "SELECT c.audio, p.off, p.len, p.parts, c.sr"
                    " FROM para AS p JOIN chapter AS c ON c.id = p.chap"
                    " WHERE p.voice = ? AND p.hash = ?",
                    (voice or "", hashes[index]),
                ).fetchone()
                if hit is not None:
                    rows[index] = hit
        items = []
        missing = []
        sr = None
        for index, text in pairs:
            hit = rows.get(index)
            pieces = _unpack_parts(hit[3]) if hit else []
            if not hit or not pieces:
                # A punctuation-only line ("……") or an untranslated leftover
                # renders no audio at all, so it is never bundled — omitting it
                # loses nothing.
                if not _is_readable(text):
                    continue
                missing.append(index)
                continue
            audio_rel, off, length, _parts, row_sr = hit
            sr = sr or float(row_sr or _SAMPLE_RATE)
            items.append({"i": index, "file": audio_rel, "h": hashes[index],
                          "off": int(off or 0), "len": int(length or 0),
                          "parts": [list(p) for p in pieces]})
        if missing:
            return {"missing": missing}
        files = {}
        for item in items:
            files.setdefault(item["file"], None)
        paths = {}
        for rel in files:
            paths[rel] = os.path.join(self.root, rel) + _AUDIO_EXT
            if not os.path.isfile(paths[rel]):
                return None
        return {
            "paths": paths,
            "sr": float(sr or _SAMPLE_RATE),
            "items": items,
            "exact": _annotate_durations(items, paths),
        }

    # -- inventory per book ------------------------------------------------
    def cached_chapters(self, book: str, voice: str) -> list[dict]:
        """List chapter bundles for one book and voice (index seek, no walk)."""
        with self._lock:
            return self._cached_chapters_locked(book, voice)

    def _cached_chapters_locked(self, book: str, voice: str) -> list[dict]:
        self._ensure_ready_locked()
        rows = self._db.execute(
            "SELECT ch, pieces, bytes FROM chapter"
            " WHERE book = ? AND voice = ? AND ver = ? ORDER BY ch",
            (book or "", voice or "", _CACHE_VER),
        ).fetchall()
        return [{"n": int(row[0]), "cached": int(row[1] or 0),
                 "bytes": int(row[2] or 0)} for row in rows]

    def _remove_bundle_locked(self, rel: str) -> tuple[int, int]:
        """Delete one bundle's two files; return ``(files, bytes)`` really gone.

        The caller decides what that means for the totals: a bundle the manifest
        knows about was counted when it was indexed, a stray file next to it was
        not (see ``delete_range``).
        """
        base = os.path.join(self.root, rel)
        self._present.pop(rel, None)
        files = 0
        freed = 0
        for path in (base + _AUDIO_EXT, base + _INDEX_EXT):
            try:
                freed += os.path.getsize(path)
            except OSError:
                pass
            try:
                os.remove(path)
                files += 1
            except OSError:
                pass
        return files, freed

    def delete_chapter(self, book: str, voice: str, ch) -> dict:
        """Drop one chapter bundle (audio + index) and its manifest rows.

        The panel offers this per chapter: a chapter rendered with a stale
        voice/setting or from a mistranslated text can be re-rendered without
        wiping the whole store. Bundles are self-contained (every paragraph
        has its own byte range in that chapter's audio), so removing both
        files leaves no orphaned pieces behind.

        Cost: one seek + one range delete on ``para(chap)``, never a scan —
        the panel felt a store-wide walk as "the delete button hangs".
        """
        book = book or ""
        voice = voice or ""
        with self._lock:
            self._ensure_ready_locked()
            self._db.execute("BEGIN IMMEDIATE")     # keep other processes' appends out
            row = self._db.execute(
                "SELECT id, audio FROM chapter"
                " WHERE book = ? AND voice = ? AND ch = ? AND ver = ?",
                (book, voice, int(ch), _CACHE_VER),
            ).fetchone()
            if row is not None:
                chap = row[0]
                rel = row[1]
            else:
                chap, rel = None, os.path.relpath(self._base(voice, book, ch),
                                                  self.root)
            files, freed = self._remove_bundle_locked(rel)
            removed = files > 0
            try:
                if chap is not None:
                    self._db.execute("DELETE FROM para WHERE chap = ?", (chap,))
                    self._db.execute("DELETE FROM chapter WHERE id = ?", (chap,))
                # Only what the manifest indexed was ever counted, and the
                # store's total adds *every* file (audio + index). Files it
                # never indexed were never counted: subtracting them would
                # clamp the size of the store to zero.
                self._db.execute(
                    "UPDATE total SET files = max(0, files - ?),"
                    " bytes = max(0, bytes - ?) WHERE id = 1",
                    (files if chap is not None else 0,
                     freed if chap is not None else 0))
                self._db.commit()
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
        return {"ch": int(ch), "deleted": removed, "bytes": freed}

    def delete_range(self, book: str, voice: str, ch_from: int, ch_to: int) -> dict:
        """Drop every chapter bundle inside ``ch_from..ch_to`` (audio + index + rows).

        Bulk counterpart of :meth:`delete_chapter` for the repair case: a run
        of chapters was translated again (or rendered with a stale voice), so
        their audio is stale too and re-rendering them one by one is tedious.
        Both ends are inclusive and swapped if they arrive reversed.

        Cost: one indexed range seek on the ``(book, voice, ch, ver)`` index
        plus one indexed delete per table — never a walk, and no parameter
        list long enough to hit SQLite's variable limit (the ``para`` rows go
        through a sub-select instead of an ``IN (?, ?, …)``).
        """
        book = book or ""
        voice = voice or ""
        lo, hi = sorted((int(ch_from), int(ch_to)))
        with self._lock:
            self._ensure_ready_locked()
            self._db.execute("BEGIN IMMEDIATE")     # keep other processes' appends out
            rows = self._db.execute(
                "SELECT audio FROM chapter"
                " WHERE book = ? AND voice = ? AND ver = ?"
                " AND ch BETWEEN ? AND ?",
                (book, voice, _CACHE_VER, lo, hi),
            ).fetchall()
            indexed = {rel for (rel,) in rows}
            # Chapters missing from the manifest may still have files on disk
            # (a store whose index was rebuilt from a partial walk); ``_base``
            # is deterministic, so covering them costs two stats each. Their
            # bytes were never counted, so they only count as freed disk.
            targets = dict.fromkeys(indexed, True)
            for ch in range(lo, hi + 1):
                rel = os.path.relpath(self._base(voice, book, ch), self.root)
                targets.setdefault(rel, False)
            freed = 0
            counted_files = 0
            counted_bytes = 0
            deleted = 0
            for rel, was_indexed in targets.items():
                files, gone = self._remove_bundle_locked(rel)
                freed += gone
                if files:
                    deleted += 1
                if was_indexed:
                    counted_files += files
                    counted_bytes += gone
            try:
                self._db.execute(
                    "DELETE FROM para WHERE chap IN (SELECT id FROM chapter"
                    " WHERE book = ? AND voice = ? AND ver = ?"
                    " AND ch BETWEEN ? AND ?)",
                    (book, voice, _CACHE_VER, lo, hi))
                self._db.execute(
                    "DELETE FROM chapter WHERE book = ? AND voice = ?"
                    " AND ver = ? AND ch BETWEEN ? AND ?",
                    (book, voice, _CACHE_VER, lo, hi))
                self._db.execute(
                    "UPDATE total SET files = max(0, files - ?),"
                    " bytes = max(0, bytes - ?) WHERE id = 1",
                    (counted_files, counted_bytes))
                self._db.commit()
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
        return {"from": lo, "to": hi, "chapters": deleted, "bytes": freed}

    def clear(self) -> dict:
        """Delete every bundle (and stray file) and empty the manifest.

        rm -rf is not an option any more: a second process may hold the
        manifest open, and on Windows that makes the directory undeletable.
        The manifest file itself stays; only its rows and the bundle files go.
        """
        with self._lock:
            self._ensure_ready_locked()
            self._present.clear()
            self._db.execute("BEGIN IMMEDIATE")     # keep other processes' appends out
            try:
                for dirpath, _dirs, names in os.walk(self.root):
                    for name in names:
                        if name == _DB_NAME or name.endswith(("-wal", "-shm")):
                            continue
                        try:
                            os.remove(os.path.join(dirpath, name))
                        except OSError:
                            pass
                self._db.execute("DELETE FROM para")
                self._db.execute("DELETE FROM chapter")
                self._db.execute(
                    "UPDATE total SET files = 0, bytes = 0 WHERE id = 1")
                self._db.commit()
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
        return self.stats()

def _append_bundle(audio_path: str, index_path: str, blob: bytes, key: str,
                   parts: list, fresh: dict) -> tuple:
    """Append one paragraph to a bundle and file it in the JSON index.

    ``fresh`` is the index document of a chapter that has none yet. Returns
    ``(entry, audio existed, index bytes before, index bytes after)``. The
    caller holds the manifest's write lock.
    """
    existed_audio = os.path.isfile(audio_path)
    try:
        index_before = os.path.getsize(index_path)
    except OSError:
        index_before = 0
    os.makedirs(os.path.dirname(audio_path), exist_ok=True)
    with open(audio_path, "ab") as fh:
        off = fh.seek(0, os.SEEK_END)
        fh.write(blob)
    # "ok": written by the duplicate-guard path. The loader prefers a repaired
    # copy over an older, unmarked entry for the same content in another chapter.
    entry = {"off": off, "len": len(blob), "ok": 1, "parts": parts}
    try:
        with open(index_path, encoding="utf-8") as fh:
            doc = json.load(fh)
        if not isinstance(doc, dict) or doc.get("v") != _CACHE_VER:
            doc = fresh
    except (OSError, ValueError):
        doc = fresh
    doc.setdefault("items", {})[key] = entry
    tmp = index_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, separators=(",", ":"))
    # Few tries: the manifest's write lock is held meanwhile.
    replace_with_retry(tmp, index_path, tries=4)
    return entry, existed_audio, index_before, os.path.getsize(index_path)

def _pack_parts(parts) -> bytes:
    """Pack ``[[start, end, frames], …]`` as little-endian u32 triplets."""
    flat = []
    for item in parts or []:
        try:
            flat.extend((int(item[0]), int(item[1]), int(item[2])))
        except (TypeError, ValueError, IndexError):
            continue
    if not flat:
        return b""
    return struct.pack("<%dI" % len(flat), *flat)

def _unpack_parts(blob) -> list:
    """Inverse of ``_pack_parts`` (the manifest stores them packed)."""
    if not blob:
        return []
    count = len(blob) // 4
    if count % 3:
        count -= count % 3
    values = struct.unpack("<%dI" % count, blob[:count * 4])
    return [[values[i], values[i + 1], values[i + 2]]
            for i in range(0, count, 3)]

def _upsert_chapter_locked(db, book: str, voice: str, ch: int, audio: str,
                           audio_bytes: int, pieces, sr) -> None:
    """Insert/refresh the ``chapter`` row of one bundle."""
    db.execute(
        "INSERT INTO chapter(book, voice, ch, ver, audio, bytes, pieces, sr,"
        " mtime) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(book, voice, ch, ver) DO UPDATE SET"
        " audio = excluded.audio, bytes = excluded.bytes,"
        " sr = excluded.sr, mtime = excluded.mtime"
        + (", pieces = pieces + 1" if pieces is None else
           ", pieces = excluded.pieces"),
        (book, voice, int(ch), _CACHE_VER, audio, int(audio_bytes),
         1 if pieces is None else int(pieces), float(sr or _SAMPLE_RATE),
         time.time()),
    )

def _chapter_id_locked(db, book: str, voice: str, ch: int):
    row = db.execute(
        "SELECT id FROM chapter WHERE book = ? AND voice = ? AND ch = ?"
        " AND ver = ?", (book or "", voice or "", int(ch), _CACHE_VER),
    ).fetchone()
    return row[0] if row else None
