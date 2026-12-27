"""Live TTS pre-render: a fixed engine pool fed by the running translation.

The old pre-render waited for the whole book, then rendered a list of chapters
one after another. What is checked here is the replacement: chapters are picked
up as the translator writes them, one shared queue keeps every engine busy, the
render never runs ahead of the translation, and it resumes from the disk cache.
"""

import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from tests.test_webui import _FakeBookDoc
from tests.web_support import _fake_take
from webui import core_runner
from pytb import tts
from pytb.runner import TtsPreRender


class _ReadyDoc(_FakeBookDoc):
    """A BookDoc whose translated chapters are decided by the test."""

    def __init__(self, texts, path="fake.epub", ready=()):
        super().__init__(texts)
        self.path = path
        self.ready = set(ready)

    def chapter_ready(self, n):
        return n in self.ready


class _FollowCase(unittest.TestCase):
    def _engine(self):
        from pytb import paths, tts

        tmp = tempfile.mkdtemp(prefix="tts_follow_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        # Extra engines enrol the stored clones; keep that out of the user's
        # real var/voices (a test must not depend on what they have cloned).
        patcher = mock.patch.object(paths, "VOICES_DIR", os.path.join(tmp, "voices"))
        patcher.start()
        self.addCleanup(patcher.stop)

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append((text, voice))
                return _fake_take(text)

        eng = tts.TTSEngine(cache_dir=tmp)
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]
        return eng, stub, tmp

    def _doc(self, texts, ready, completed=False):
        """A book in a temp dir, with the checkpoint a translator writes."""
        tmp = tempfile.mkdtemp(prefix="tts_follow_book_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "book.epub")
        doc = _ReadyDoc(texts, path=path, ready=ready)
        self._checkpoint(path, max(ready or [0]), to=len(texts),
                         completed=completed)
        return doc

    def _translate(self, doc, ready, completed=False):
        """The translator reached more chapters: move the checkpoint."""
        doc.ready = set(ready)
        self._checkpoint(doc.path, max(ready or [0]), to=len(doc.chapters),
                         completed=completed)

    def _job(self, eng, doc, workers=None, finished=None, chapters=0):
        eng.start_cache(doc, "v1", 1, chapters, book="book.epub",
                        workers=workers, follow=True, is_finished=finished,
                        loader=lambda _path: doc)
        job = eng._job
        job.poll_interval = 0.02
        job.wait_timeout = 30          # the frontier must outlive a slow test
        return job

    def _wait(self, eng, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            st = eng.cache_status()["job"]
            if st and st["state"] != "running":
                return st
            time.sleep(0.01)
        return eng.cache_status()["job"]

    def _wait_for(self, predicate, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def _checkpoint(self, path, last, to=None, completed=False):
        import json

        with open(f"{path}.checkpoint.json", "w", encoding="utf-8") as f:
            json.dump({"last_completed_chapter": last,
                       "to_chapter": to if to is not None else last,
                       "completed": completed}, f)


TEXT = "Đoạn văn số %d, đủ dài để chia thành một mảnh riêng khi đọc."


class TestFollowPreRender(_FollowCase):
    def test_chapters_are_rendered_as_the_translator_finishes_them(self):
        eng, stub, _tmp = self._engine()
        doc = self._doc({n: [TEXT % n] for n in (1, 2, 3)}, ready={1})
        job = self._job(eng, doc)

        self.assertTrue(
            self._wait_for(lambda: eng.inspect_cache(doc, 1, "v1")["cached"] > 0,
                           timeout=15),
            f"chapter 1 was never rendered: {eng.cache_status()['job']}")
        self.assertEqual(eng.inspect_cache(doc, 2, "v1")["cached"], 0,
                         "rendered a chapter the translator had not reached")
        self.assertEqual(job.state, "running")
        self.assertTrue(self._wait_for(lambda: job.waiting_chapter == 2))

        self._translate(doc, {1, 2})
        self.assertTrue(
            self._wait_for(lambda: eng.inspect_cache(doc, 2, "v1")["cached"] > 0,
                           timeout=15),
            f"chapter 2 was not picked up once translated: "
            f"{eng.cache_status()['job']}")

        self._translate(doc, {1, 2, 3}, completed=True)
        st = self._wait(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["ch_done"], 3)
        self.assertEqual(st["skipped_chapters"], [])
        for n in (1, 2, 3):
            inv = eng.inspect_cache(doc, n, "v1")
            self.assertEqual(inv["cached"], inv["pieces"], f"chapter {n} incomplete")

    def test_the_pre_cache_window_is_respected(self):
        """Job option: only chapters 2-3 may be pre-cached, even though the
        translator finished chapters 1-4."""
        eng, _stub, _tmp = self._engine()
        doc = self._doc({n: [TEXT % n] for n in (1, 2, 3, 4)}, ready={1, 2, 3, 4})
        eng.start_cache(doc, "v1", 2, 2, book="book.epub", workers=1,
                        follow=True, is_finished=lambda: True,
                        loader=lambda _path: doc)
        job = eng._job
        job.poll_interval = 0.02
        job.wait_timeout = 30
        st = self._wait(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["ch_from"], 2)
        self.assertEqual(st["ch_done"], 2)
        self.assertEqual(eng.inspect_cache(doc, 1, "v1")["cached"], 0,
                         "chapter before the window was rendered")
        self.assertEqual(eng.inspect_cache(doc, 4, "v1")["cached"], 0,
                         "chapter after the window was rendered")
        for n in (2, 3):
            inv = eng.inspect_cache(doc, n, "v1")
            self.assertEqual(inv["cached"], inv["pieces"], f"chapter {n} incomplete")

    def test_two_finished_chapters_share_one_queue(self):
        """Both chapters are handed to the engines at once, so no engine sits
        idle on its own chapter while the other chapter waits."""
        eng, stub, _tmp = self._engine()
        texts = {n: [TEXT % n, TEXT % (n * 10)] for n in (1, 2)}
        doc = self._doc(texts, ready={1, 2})
        job = self._job(eng, doc)

        self.assertTrue(
            self._wait_for(lambda: job._batch_chs == [1, 2]),
            f"batch never covered both chapters: {job._batch_chs}")
        st = self._wait(eng)
        self.assertEqual(st["state"], "done", st)
        for n in (1, 2):
            inv = eng.inspect_cache(doc, n, "v1")
            self.assertEqual(inv["cached"], inv["pieces"], f"chapter {n}")
        # Identical clauses are memoized, so fewer pieces than planned are
        # synthesized — but both chapters were rendered from one batch.
        self.assertGreater(len(stub.calls), 0)
        self.assertEqual(st["ch_done"], 2)

    def test_the_engine_count_is_fixed_in_follow_mode(self):
        eng, _stub, _tmp = self._engine()
        doc = self._doc({1: [TEXT % 1]}, ready={1})
        job = self._job(eng, doc, workers=3)
        self.assertEqual(job.workers, 3)
        self.assertFalse(job.auto, "follow mode must not scale per chapter")
        self._wait(eng)

        # No workers= means the pool size, not the per-chapter auto value.
        eng2, _stub2, _tmp2 = self._engine()
        doc2 = self._doc({1: [TEXT % 1]}, ready={1})
        job2 = self._job(eng2, doc2)
        job2.poll_interval = 0.02
        self.assertGreaterEqual(job2.workers, 1)
        self.assertFalse(job2.auto)
        self._wait(eng2)

    def test_nothing_more_is_rendered_once_the_translation_is_finished(self):
        eng, _stub, _tmp = self._engine()
        doc = self._doc({1: [TEXT % 1], 2: ["still Chinese source text"]},
                        ready={1})
        finished = threading.Event()
        self._job(eng, doc, finished=finished.is_set)

        self.assertTrue(self._wait_for(
            lambda: eng.inspect_cache(doc, 1, "v1")["cached"] > 0))
        self.assertEqual(eng.cache_status()["job"]["state"], "running")
        finished.set()                       # the translation job ended
        st = self._wait(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["skipped_chapters"], [2])
        self.assertEqual(eng.inspect_cache(doc, 2, "v1")["cached"], 0)

    def test_a_resumed_job_continues_from_the_disk_cache(self):
        eng, stub, _tmp = self._engine()
        texts = {1: [TEXT % 1], 2: [TEXT % 2]}
        doc = self._doc(texts, ready={1})
        self._job(eng, doc)
        self.assertTrue(self._wait_for(
            lambda: eng.inspect_cache(doc, 1, "v1")["cached"] > 0))
        eng.stop_cache()
        self._wait(eng)
        calls_before = len(stub.calls)

        # Restart / resume: the same cache, the same book, chapter 2 now done.
        doc2 = self._doc(texts, ready={1, 2})
        self._job(eng, doc2)
        st = self._wait(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(eng.inspect_cache(doc2, 1, "v1")["cached"],
                         eng.inspect_cache(doc2, 1, "v1")["pieces"])
        # Chapter 1 came off disk; only chapter 2 was synthesized.
        self.assertEqual(len(stub.calls), calls_before + 1)
        self.assertEqual(st["skipped_chapters"], [])

    def test_a_stopped_follow_job_stops_rendering(self):
        eng, stub, _tmp = self._engine()
        texts = {1: [TEXT % n for n in range(1, 6)]}
        doc = self._doc(texts, ready={1})
        self._job(eng, doc)
        self.assertTrue(self._wait_for(lambda: bool(stub.calls)))
        eng.stop_cache()
        st = self._wait(eng)
        self.assertEqual(st["state"], "stopped", st)
        rendered = len(stub.calls)
        time.sleep(0.2)
        self.assertEqual(len(stub.calls), rendered)


class TestDeleteCachedChapter(_FollowCase):
    def _cache_two(self, eng, doc):
        eng.start_cache(doc, "v1", 1, 2, book="book.epub", workers=1)
        self._wait(eng)
        for n in (1, 2):
            self.assertGreater(eng.inspect_cache(doc, n, "v1")["cached"], 0)

    def test_one_chapter_can_be_deleted_without_touching_the_other(self):
        eng, stub, _tmp = self._engine()
        doc = self._doc({n: [TEXT % n] for n in (1, 2)}, ready={1, 2})
        self._cache_two(eng, doc)
        before = eng.disk.stats()
        listing = eng.cached_chapters(doc, "v1")["chapters"]
        self.assertEqual([item["n"] for item in listing], [1, 2])

        data = eng.delete_cached_chapter(doc, 1, "v1")
        self.assertTrue(data["deleted"])
        self.assertGreater(data["bytes"], 0)
        # The answer no longer carries a listing: rebuilding it walks every
        # index file in the store (~4 s on a 19 GB cache), and the panel drops
        # the row itself instead.
        self.assertNotIn("chapters", data)
        self.assertEqual([item["n"] for item in eng.cached_chapters(doc, "v1")["chapters"]], [2])
        after = eng.disk.stats()
        self.assertEqual(after["files"], before["files"] - 2)
        self.assertEqual(after["bytes"], before["bytes"] - data["bytes"])
        self.assertEqual(eng.inspect_cache(doc, 1, "v1")["cached"], 0)
        inv2 = eng.inspect_cache(doc, 2, "v1")
        self.assertEqual(inv2["cached"], inv2["pieces"])

        # The paragraph is a miss again, so a later pre-render refills it.
        text = TEXT % 1
        self.assertFalse(eng.disk.has_item("v1", text, 1))
        self._translate(doc, {1})
        eng.start_cache(doc, "v1", 1, 1, book="book.epub", workers=1)
        self._wait(eng)
        self.assertGreater(eng.inspect_cache(doc, 1, "v1")["cached"], 0)

    def test_deleting_a_chapter_that_is_not_cached_is_a_no_op(self):
        eng, _stub, _tmp = self._engine()
        doc = self._doc({1: [TEXT % 1]}, ready={1})
        data = eng.delete_cached_chapter(doc, 1, "v1")
        self.assertFalse(data["deleted"])
        self.assertEqual(data["bytes"], 0)
        self.assertEqual(eng.cached_chapters(doc, "v1")["chapters"], [])

    def test_deleting_a_chapter_never_rescans_the_store(self):
        """Reported: "nhấn nút xóa cache của chapter phản hồi quá lâu".

        The delete used to rebuild the whole disk index (~10 s) and then the
        chapter listing (~4 s) before answering. Now it is one manifest seek
        plus the two unlinks plus one range delete — no walk anywhere.
        """
        from pytb import tts

        eng, _stub, _tmp = self._engine()
        doc = self._doc({n: [TEXT % n] for n in (1, 2)}, ready={1, 2})
        self._cache_two(eng, doc)
        disk = eng.disk
        walks = {"n": 0}
        real = os.walk

        def counting(*args, **kwargs):
            walks["n"] += 1
            return real(*args, **kwargs)

        with mock.patch.object(tts.engine.os, "walk", counting):
            data = disk.delete_chapter("book.epub", "v1", 1)
            listing = disk.cached_chapters("book.epub", "v1")
            stats = disk.stats()

        self.assertTrue(data["deleted"])
        self.assertEqual(walks["n"], 0, "the delete walked the store")
        self.assertEqual([item["n"] for item in listing], [2])
        self.assertGreater(stats["files"], 0)
    def test_an_out_of_range_chapter_is_rejected(self):
        eng, _stub, _tmp = self._engine()
        doc = self._doc({1: [TEXT % 1]}, ready={1})
        with self.assertRaises(ValueError):
            eng.delete_cached_chapter(doc, 9, "v1")
        with self.assertRaises(ValueError):
            eng.delete_cached_chapter(doc, 0, "v1")


if __name__ == "__main__":
    unittest.main()

class TestPreRenderEngineLog(unittest.TestCase):
    """The pool runs in the job's worker process, so the job log is the only
    place that can say which chapter each extra engine is rendering."""

    def _prerender(self):
        lines = []
        return TtsPreRender("out.epub", lambda: False, lines.append,
                            workers=3), lines

    STATUS = {
        "state": "running",
        "workers": 3,
        "ch_done": 4,
        "active": [
            {"slot": 1, "ch": 10, "piece": 14, "pieces": 15},
            {"slot": 3, "ch": 11, "piece": 2, "pieces": 80},
        ],
    }

    def test_every_engine_is_named_with_its_chapter(self):
        prerender, lines = self._prerender()
        prerender._report_engines(self.STATUS)
        self.assertEqual(
            lines,
            ["TTS pre-render engines: 1) ch 10 ¶ 14/15, 2) idle, "
             "3) ch 11 ¶ 2/80 (4 chapter(s) done)"],
        )

    def test_the_same_state_is_logged_only_once(self):
        prerender, lines = self._prerender()
        prerender._report_engines(self.STATUS)
        prerender._report_engines(dict(self.STATUS))
        self.assertEqual(len(lines), 1)

    def test_a_change_is_logged_after_the_throttle_window(self):
        prerender, lines = self._prerender()
        with mock.patch.object(core_runner, "PRERENDER_LOG_SECS", 0):
            prerender._report_engines(self.STATUS)
            moved = dict(self.STATUS, active=[{"slot": 2, "ch": 12, "piece": 1,
                                               "pieces": 40}])
            prerender._report_engines(moved)
        self.assertEqual(len(lines), 2)
        self.assertIn("2) ch 12", lines[1])

    def test_the_lines_cover_an_engine_that_is_loading_a_chapter(self):
        """A slot with no piece yet still shows the chapter it is on."""
        self.assertEqual(
            TtsPreRender._engine_lines({"workers": 1,
                                        "active": [{"slot": 1, "ch": 266}]}),
            "TTS pre-render engines: 1) ch 266",
        )

class TestPreRenderWindow(unittest.TestCase):
    """Job options `tts_precache_from` / `tts_precache_to` bound the pool."""

    def _run_prerender(self, ch_from=None, ch_to=None, chapters=10):
        from pytb import tts

        doc = mock.Mock()
        doc.chapters = [{"title": f"Chương {n}"} for n in range(1, chapters + 1)]
        engine = mock.Mock()
        engine.state = "ready"
        engine.error = None
        engine.cache_status.return_value = {"job": {"state": "done"}}
        engine.start_cache.return_value = mock.Mock()
        lines = []
        prerender = TtsPreRender("out.epub", lambda: False, lines.append,
                                 workers=3, ch_from=ch_from, ch_to=ch_to)
        with mock.patch.object(tts, "ENGINE", engine),                      mock.patch("webui.reader.load_book", return_value=doc):
            prerender._run()
        return engine, lines

    def test_the_window_is_handed_to_the_cache_job(self):
        engine, lines = self._run_prerender(5, 7)
        kwargs = engine.start_cache.call_args.kwargs
        self.assertEqual(kwargs["ch_from"], 5)
        self.assertEqual(kwargs["chapters"], 3)
        self.assertTrue(kwargs["follow"])
        self.assertIn("chapters 5-7 of 10", lines[0])

    def test_no_window_means_the_whole_book(self):
        engine, lines = self._run_prerender()
        kwargs = engine.start_cache.call_args.kwargs
        self.assertEqual(kwargs["ch_from"], 1)
        self.assertEqual(kwargs["chapters"], 10)
        self.assertIn("chapters 1-10 of 10", lines[0])

    def test_the_end_is_clamped_to_the_book(self):
        engine, _lines = self._run_prerender(8, 99)
        kwargs = engine.start_cache.call_args.kwargs
        self.assertEqual(kwargs["ch_from"], 8)
        self.assertEqual(kwargs["chapters"], 3)

    def test_an_inverted_window_renders_nothing(self):
        engine, lines = self._run_prerender(8, 3)
        engine.start_cache.assert_not_called()
        self.assertIn("range 8-3 is empty", lines[0])

    def test_blank_bounds_mean_unset(self):
        self.assertIsNone(core_runner._as_chapter(None))
        self.assertIsNone(core_runner._as_chapter(""))
        self.assertIsNone(core_runner._as_chapter(0))
        self.assertIsNone(core_runner._as_chapter("abc"))
        self.assertEqual(core_runner._as_chapter("12"), 12)
        self.assertEqual(core_runner._as_chapter(4.9), 4)


class TestWorkerEngineRelease(_FollowCase):
    """A finished job must hand its engine copies back.

    Each extra engine is a whole copy of the ViNeu model — measured at 1.45 GB
    private / 1.1 GB resident — and the pool outlives the job that built it: an
    idle server was holding four of them (~5.8 GB) after one pre-render. Dropping
    the slots returns the memory; the next job rebuilds them lazily.
    """

    def _engine_with_factory(self):
        eng, stub, tmp = self._engine()

        class _SlotStub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def add_voice(self, name, path, denoise=False, description=""):
                return name

            def remove_voice(self, name):
                return None

            def infer(self, text, voice=None):
                self.calls.append((text, voice))
                return _fake_take(text)

        built = []

        def factory():
            slot = _SlotStub()
            built.append(slot)
            return slot

        eng._synth_factory = factory
        return eng, stub, built, tmp

    def test_releasing_drops_every_extra_engine_and_keeps_the_warm_one(self):
        eng, stub, built, _tmp = self._engine_with_factory()
        slots = eng.synth_slots(3, "v1")
        self.assertEqual(len(slots), 3)
        self.assertEqual(len(built), 2, "two extra engines were expected")
        self.assertEqual(len(eng._slots), 2)

        self.assertEqual(eng.release_slots(), 2)
        self.assertEqual(eng._slots, [])
        self.assertIs(eng._tts, stub, "the warm engine must survive the release")
        # Playback asks for one slot: it must be the warm engine, not a new load.
        again = eng.synth_slots(1, "v1")
        self.assertEqual(len(again), 1)
        self.assertIs(again[0].tts, stub)
        self.assertEqual(len(built), 2, "releasing must not trigger a reload")

    def test_releasing_an_empty_pool_is_a_no_op(self):
        eng, _stub, _built, _tmp = self._engine_with_factory()
        self.assertEqual(eng.release_slots(), 0)
        self.assertEqual(eng._slots, [])

    def test_a_finished_job_releases_its_workers(self):
        eng, stub, _built, _tmp = self._engine_with_factory()
        eng.synth_slots(2, "v1")            # the pool the job would have built
        released = []
        orig = eng.release_slots

        def spy():
            count = orig()
            released.append(count)
            return count

        eng.release_slots = spy
        doc = self._doc({1: [TEXT % 1]}, ready={1}, completed=True)
        self._job(eng, doc, workers=2, finished=lambda: True)
        status = self._wait(eng)
        self.assertIn(status["state"], ("done", "stopped", "error"))
        # The state flips before the finally body runs, so wait for the release.
        self.assertTrue(self._wait_for(lambda: released, timeout=5),
                        "the job never released its engines")
        self.assertEqual(len(released), 1)
        self.assertGreaterEqual(released[0], 1)
        self.assertEqual(eng._slots, [])
        self.assertIs(eng._tts, stub)


class TestOnnxModelDir(unittest.TestCase):
    """A fresh process must not fall back to the HuggingFace cache.

    ONNX Runtime rejects external data (``vieneu_backbone_shared.data``) that
    resolves outside the model directory, and HF's cache stores the graph and
    its data as two blobs in two folders — so ``Vieneu()`` with no ``onnx_dir``
    fails to load at all (measured on a restart: read-aloud 503 forever while
    the already-running server was still fine).
    """

    def test_the_local_copy_is_used_when_it_exists(self):
        from pytb.tts import model

        with mock.patch.object(model, "onnx_dir", return_value="/models/x"):
            with mock.patch("vieneu.Vieneu") as vieneu:
                model.build_tts()
        vieneu.assert_called_once_with(onnx_dir="/models/x")

    def test_without_the_copy_it_still_tries_and_says_so(self):
        from pytb.tts import model

        with mock.patch.object(model, "onnx_dir", return_value=None):
            with mock.patch("vieneu.Vieneu") as vieneu:
                with self.assertLogs(level="WARNING") as logs:
                    model.build_tts()
        vieneu.assert_called_once_with()
        self.assertIn("HuggingFace cache", "\n".join(logs.output))

    def test_a_missing_directory_is_not_handed_to_the_engine(self):
        from pytb.tts import model

        self.assertIsNone(model.onnx_dir("/nowhere/at/all"))

    def test_the_path_lives_under_the_cache_dir(self):
        from pytb import paths

        self.assertTrue(
            os.path.abspath(paths.TTS_MODEL_DIR).startswith(
                os.path.abspath(paths.CACHE_DIR))
        )
