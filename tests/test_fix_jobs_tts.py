"""Regressions for the read-aloud store, live pre-render and offline packs."""

import json
import multiprocessing
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ebooklib import epub

from pytb import tts
from pytb.epub_utils import iter_chapters, save_epub
from pytb.tts import cache as cache_mod
from pytb.tts import offline
from pytb.tts.cache import TTSChapterCache
from tests.web_support import _fake_take

SOURCE = {"zh": "这一章还没有翻译，需要等待翻译完成之后才能朗读。",
          "en": "This chapter is still in the source language and must wait."}


def _write_paragraphs(root, tag, count):
    """Child process: file ``count`` paragraphs into the same chapter."""
    store = TTSChapterCache(root)
    rng = np.random.default_rng(ord(tag))
    for i in range(count):
        store.put_item("v", "b.epub", 1, f"{tag} {i}", [("x", 0, 1)],
                       [rng.random(1200, dtype=np.float32) * 0.5], 48000)
    store.close()


class _TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fix_tts_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def store(self, name="tts"):
        store = TTSChapterCache(os.path.join(self.tmp, name))
        self.addCleanup(store.close)
        return store


class FollowRealBookTest(_TempCase):
    """The live pre-render against a real EPUB that grows, not a live fake."""

    CHAPTERS = 3

    def _book(self, lang):
        self.src = os.path.join(self.tmp, "in.epub")
        self.out = os.path.join(self.tmp, "out.epub")
        book = epub.EpubBook()
        book.set_identifier("x")
        book.set_title("t")
        book.set_language(lang)
        for n in range(1, self.CHAPTERS + 1):
            item = epub.EpubHtml(uid=f"c{n}", title=f"C{n}", file_name=f"c{n}.xhtml")
            item.content = f"<html><body><p>{SOURCE[lang]} {n}</p></body></html>"
            book.add_item(item)
            book.spine.append(item)
        book.spine = [i for i in book.spine if i != "nav"]
        book.add_item(epub.EpubNcx())
        epub.write_epub(self.src, book)
        self.book = epub.read_epub(self.src)

    def _translate(self, n):
        list(iter_chapters(self.book))[n - 1].content = (
            f"<html><body><p>Chương {n} đã dịch xong rồi nhé.</p></body></html>").encode()
        save_epub(self.book, self.out, source_path=self.src)
        with open(self.out + ".checkpoint.json", "w", encoding="utf-8") as handle:
            json.dump({"last_completed_chapter": n, "to_chapter": self.CHAPTERS,
                       "done_ranges": [[1, n]], "completed": n == self.CHAPTERS}, handle)

    def _follow(self, lang):
        from webui import reader

        said = []

        class _Model:
            sample_rate = 48000

            def infer(self, text, voice=None, **_kw):
                said.append(text)
                return _fake_take(text)

        self._book(lang)
        self._translate(1)
        engine = tts.TTSEngine(cache_dir=os.path.join(self.tmp, "tts"))
        self.addCleanup(engine.disk.close)
        engine._tts, engine.state = _Model(), "ready"
        engine.default_voice, engine.voices = "v", [{"id": "v"}]
        engine.start_cache(reader.load_book(self.out), "v", 1, self.CHAPTERS,
                           book="out.epub", workers=1, follow=True,
                           is_finished=lambda: False, loader=reader.load_book)
        job = engine._job
        job.poll_interval = 0.02
        for n in range(2, self.CHAPTERS + 1):
            time.sleep(0.3)             # the job looks at the untranslated text
            self._translate(n)
        deadline = time.time() + 20
        while job.state == "running" and time.time() < deadline:
            time.sleep(0.02)
        status = job.status()
        self.assertEqual((status["state"], status["skipped_chapters"]), ("done", []), status)
        self.assertTrue(all("đã dịch" in text for text in said), said)
        fresh = reader.load_book(self.out)
        for n in range(1, self.CHAPTERS + 1):
            state = engine.inspect_cache(fresh, n, "v")
            self.assertEqual(state["cached"], state["pieces"], f"chapter {n}")
        return engine, fresh

    def test_new_chapters_are_read_from_their_translation(self):
        engine, doc = self._follow("zh")
        # Everything is cached now: a second run counts the chapters as done.
        engine.start_cache(doc, "v", 1, self.CHAPTERS, workers=1, follow=True,
                           is_finished=lambda: True, loader=lambda _p: doc)
        while engine._job.state == "running":
            time.sleep(0.02)
        self.assertEqual(engine._job.status()["ch_done"], self.CHAPTERS)

    def test_an_english_source_is_not_mistaken_for_a_translation(self):
        self._follow("en")

    def test_a_follow_job_without_a_loader_is_refused(self):
        engine = tts.TTSEngine(cache_dir=os.path.join(self.tmp, "tts"))
        self.addCleanup(engine.disk.close)
        with self.assertRaises(ValueError):
            engine.start_cache(object(), "v", 1, 1, follow=True)


class SharedStoreTest(_TempCase):
    def test_two_processes_never_share_a_byte_range(self):
        root = os.path.join(self.tmp, "tts")
        self.store().warm_index()
        ctx = multiprocessing.get_context("spawn")
        procs = [ctx.Process(target=_write_paragraphs, args=(root, tag, 60))
                 for tag in "AB"]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join()
        store = self.store()
        store.warm_index()
        rows = store._db.execute("SELECT off, len FROM para ORDER BY off").fetchall()
        self.assertEqual(len(rows), 120)
        for (off, length), (after, _len) in zip(rows, rows[1:]):
            self.assertLessEqual(off + length, after)
        with open(store._base("v", "b.epub", 1) + ".json", encoding="utf-8") as handle:
            self.assertEqual(len(json.load(handle)["items"]), 120)

    def test_a_locked_manifest_is_not_thrown_away(self):
        _write_paragraphs(os.path.join(self.tmp, "tts"), "A", 1)
        store = self.store()
        holder = sqlite3.connect(store._db_path)
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE")
        with mock.patch.object(cache_mod, "_DB_TIMEOUT", 0.1), \
                mock.patch.object(store, "_drop_db_locked") as drop:
            with self.assertRaises(sqlite3.OperationalError):
                store.stats()
        drop.assert_not_called()
        holder.rollback()
        self.assertEqual(store.stats()["files"], 2)

    def test_a_corrupt_manifest_is_still_rebuilt(self):
        _write_paragraphs(os.path.join(self.tmp, "tts"), "A", 1)
        store = self.store()
        for ext in ("-wal", "-shm"):
            if os.path.exists(store._db_path + ext):
                os.remove(store._db_path + ext)
        with open(store._db_path, "wb") as handle:
            handle.write(b"not a database at all" * 100)
        self.assertTrue(store.has_item("v", "A 0", 1) or store.stats()["files"] >= 2)

    def test_a_failed_background_build_is_logged(self):
        store = self.store()
        with mock.patch.object(store, "warm_index", side_effect=OSError("disk gone")), \
                self.assertLogs(level="ERROR"):
            store.warm_async()
            time.sleep(0.3)

    def test_rendering_a_piece_twice_counts_its_bytes_once(self):
        engine = tts.TTSEngine()
        for _ in range(100):
            engine._cache_put(("v", "p", "same"), b"", None, size=1_000_000)
        self.assertEqual((len(engine._cache), engine._cache_bytes), (1, 1_000_000))


class StalePackTest(_TempCase):
    """An offline pack follows the chapter it was made from (MP3 fallback, no ffmpeg)."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(offline, "ffmpeg_path", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.packs = offline.OfflinePacks(os.path.join(self.tmp, "packs"))
        self.disk = self.store()

    def _info(self, *texts):
        rng = np.random.default_rng(1)
        for text in texts:
            samples = rng.random(24000 + 100 * len(text), dtype=np.float32) * 0.1
            self.disk.put_item("v", "b", 1, text, [("x", 0, len(text))], [samples], 48000)
        return self.disk.chapter_audio("b", "v", 1, list(enumerate(texts)))

    def test_a_retranslated_chapter_gets_a_new_pack(self):
        old = self._info("Câu cũ một.", "Câu cũ hai.")
        first = self.packs.build("b", "v", 1, 24, old)
        new = self.packs.build("b", "v", 1, 24, self._info("Bản dịch mới."))
        self.assertEqual((len(first["items"]), len(new["items"])), (2, 1))
        self.assertEqual(self.packs.meta("b", "v", 1, 24), new)

    def test_a_pack_from_an_older_version_is_checked_not_rebuilt(self):
        info = self._info("Câu một.", "Câu số hai.")
        doc = self.packs.build("b", "v", 1, 24, info)
        del doc["src"]
        offline._save_json(self.packs.meta_path("b", "v", 1, 24), doc)
        with mock.patch.object(self.packs, "_build_locked") as rebuild:
            self.packs.build("b", "v", 1, 24, info)
            rebuild.assert_not_called()
            self.packs.build("b", "v", 1, 24, self._info("Bản dịch mới."))
            rebuild.assert_called_once()

    def test_switching_encoders_drops_the_outdated_file(self):
        info = self._info("Câu một.")
        base = self.packs.base("b", "v", 1, 24)
        os.makedirs(os.path.dirname(base))
        with open(base + ".ogg", "wb") as handle:
            handle.write(b"old")
        self.packs.build("b", "v", 1, 24, info)
        self.assertTrue(self.packs.audio_path("b", "v", 1, 24).endswith(".mp3"))


class OfflineRoutesTest(_TempCase):
    def setUp(self):
        super().setUp()
        from flask import Flask
        import webui.api.tts_offline as routes

        self.routes = routes
        self.path = os.path.join(self.tmp, "book.epub")
        doc = mock.Mock(path=self.path, chapters=[{}, {}])
        for target, name, value in (
                (routes, "_reader_doc_for", lambda _path: (doc, None)),
                (routes.reader, "load_book", lambda _path: doc),
                (routes, "_JOBS", {}),
                (offline, "PACKS", offline.OfflinePacks(os.path.join(self.tmp, "packs")))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        app = Flask("offline-test")
        app.register_blueprint(routes.bp)
        self.client = app.test_client()

    def _state(self):
        url = "/api/tts/offline/status?path=" + self.path
        deadline = time.time() + 5
        while time.time() < deadline:
            state = self.client.get(url).get_json()
            if state["state"] != "running":
                break
            time.sleep(0.01)
        return state

    def _build(self):
        return self.client.post("/api/tts/offline/build", json={"path": self.path})

    def test_a_locked_manifest_does_not_leave_the_build_running(self):
        with mock.patch.object(self.routes, "_chapter_info",
                               side_effect=sqlite3.OperationalError("locked")):
            self._build()
            state = self._state()
        self.assertEqual((state["state"], state["done"]), ("done", 2))
        self.assertIn("locked", state["error"])

    def test_an_unexpected_error_ends_the_build(self):
        with mock.patch.object(self.routes, "_chapter_info", side_effect=MemoryError), \
                mock.patch("threading.excepthook"):
            self._build()
            self.assertEqual(self._state()["state"], "error")

    def test_stop_finds_the_build_by_the_same_path(self):
        with mock.patch.object(self.routes, "_chapter_info",
                               side_effect=lambda *_a: time.sleep(0.3)):
            self._build()
            answer = self.client.post("/api/tts/offline/build/stop",
                                      json={"path": self.path})
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(self._state()["state"], "stopped")

    def test_a_chapter_without_its_new_audio_does_not_serve_the_old_pack(self):
        url = "/api/tts/offline/chapter?n=1&meta=1&path=" + self.path
        with mock.patch.object(offline.PACKS, "meta", return_value={"items": []}), \
                mock.patch.object(offline.PACKS, "audio_path", return_value="x.ogg"):
            with mock.patch.object(self.routes, "_chapter_info",
                                   return_value={"missing": [0]}):
                self.assertEqual(self.client.get(url).status_code, 409)
            with mock.patch.object(self.routes, "_chapter_info", return_value=None):
                self.assertEqual(self.client.get(url).status_code, 200)


if __name__ == "__main__":
    unittest.main()
