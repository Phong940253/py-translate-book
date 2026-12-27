"""Pre-rendering a chapter range while the book translates."""

import os
import atexit
import base64
import hashlib
import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ebooklib import epub

from pytb.engines.base import TranslationEngine
from webui import app as webui_app

from tests.web_support import (
    _fake_take,  # noqa: F401  (shared fixtures)
    PROJECT_ROOT,
    BadStructureEngine,
    StubEngine,
    WebUITestCase,
    _FakeBookDoc,
    _make_epub,
    _make_epub_with_cover,
    _PNG,
    _SubprocSlowEngine,
)




class TtsPrerenderTests(WebUITestCase):
    def test_tts_cache_job_renders_chapters_and_skips_cached(self):
        from webui import reader

        eng, stub, _tmp = self._disk_engine()
        doc = _FakeBookDoc({
            1: ["Câu đầu tiên đủ dài để tách thành mảnh. Câu hai cũng đủ dài vậy."],
            2: ["Chương hai chỉ có một đoạn ngắn."],
        })
        eng.start_cache(doc, "v1", 1, 2, book="book.epub")
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["book"], "book.epub")
        self.assertEqual(st["ch_done"], 2)
        self.assertEqual(st["chars_done"], st["chars_total"])
        plan_len = sum(len(reader.TTSEngine.piece_plan(it["text"]))
                       for n in (1, 2) for it in doc.chapter(n)["items"])
        self.assertEqual(len(stub.calls), plan_len)
        for n in (1, 2):
            inv = eng.inspect_cache(doc, n, "v1")
            self.assertGreater(inv["pieces"], 0)
            self.assertEqual(inv["cached"], inv["pieces"])
        self.assertGreater(eng.disk.stats()["bytes"], 0)

        # re-run: everything comes off disk, the model is not called again
        calls = len(stub.calls)
        eng.start_cache(doc, "v1", 1, 2)
        st2 = self._wait_job(eng)
        self.assertEqual(st2["state"], "done", st2)
        self.assertEqual(len(stub.calls), calls)

    def test_tts_cache_job_stop_halts_between_pieces(self):
        import threading

        from webui import reader

        gate = threading.Event()
        tmp = tempfile.mkdtemp(prefix="tts_cache_stop_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        class _GatedStub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                gate.wait(5)          # hold the first piece
                return _fake_take(text)

        eng = reader.TTSEngine(cache_dir=tmp)
        stub = _GatedStub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]

        doc = _FakeBookDoc({1: ["Đoạn một đủ dài để thành một mảnh riêng.",
                                "Đoạn hai cũng thế, dài vừa đủ cho một mảnh."]})
        eng.start_cache(doc, "v1", 1, 1)
        deadline = time.time() + 5
        while not stub.calls and time.time() < deadline:
            time.sleep(0.01)
        self.assertTrue(stub.calls, "job never reached the model")
        eng.stop_cache()
        gate.set()
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "stopped")
        self.assertEqual(len(stub.calls), 1)   # held piece done, then stopped

    def test_pre_render_waits_for_translation_instead_of_validating_first(self):
        """Nothing is checked when the button is pressed: a chapter that is
        still untranslated is waited for, and only skipped when it cannot
        arrive (the finished translation job never covered it)."""
        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_wait_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "book.epub")

        class _Doc(_FakeBookDoc):
            """translated: chapters already done; the checkpoint is the job."""

            def __init__(self, texts, done):
                super().__init__(texts)
                self.path = path
                self.done = done

            def chapter_ready(self, n):
                return n in self.done

        texts = {n: [f"Đoạn văn của chương {n}, đủ dài để thành một mảnh."]
                 for n in range(1, 6)}

        eng, stub, _tmp = self._disk_engine()
        eng_job = None

        def start(doc):
            nonlocal eng_job
            eng_job = eng.start_cache(doc, "v1", 1, 5)
            eng_job = {"job": eng_job}
            eng.cache_status  # noqa: B018
            job = eng._job
            job.poll_interval = 0.02
            job.wait_timeout = 0.3
            return job

        # The translation job never covered chapters 4-5 and has finished:
        # those are skipped, 1-3 render, and pressing the button was accepted
        # even though nothing was translated at that moment.
        # A real pre-render starts while the translation is still running, so
        # the checkpoint exists but the chapters are not written yet. Writing
        # it before the job starts keeps this test off the thread's first poll.
        with open(f"{path}.checkpoint.json", "w", encoding="utf-8") as f:
            f.write('{"last_completed_chapter": 3, "to_chapter": 5, '
                    '"completed": false}')
        doc = _Doc(texts, set())
        job = start(doc)
        self.assertEqual(job.chapters, 5)             # full range accepted
        job.doc.done = {1, 2, 3}                      # appears while waiting
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["skipped_chapters"], [4, 5])
        self.assertEqual(st["ch_done"], 5)
        self.assertTrue(stub.calls, "nothing was rendered")
        self.assertGreater(eng.inspect_cache(doc, 1, "v1")["cached"], 0)
        self.assertEqual(eng.inspect_cache(doc, 4, "v1")["cached"], 0)

    def test_pre_render_picks_up_chapters_translated_while_it_runs(self):
        """A chapter still untranslated when the job starts is rendered once
        the translation job reaches it — the range is never clamped up front."""
        import threading

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_catchup_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "book.epub")
        converted = threading.Event()

        class _Doc(_FakeBookDoc):
            def __init__(self, texts):
                super().__init__(texts)
                self.path = path

            def chapter_ready(self, n):
                return converted.is_set() or n == 1

        eng, stub, _tmp = self._disk_engine()
        doc = _Doc({1: ["Chương một đã dịch, đủ dài để thành một mảnh."],
                    2: ["Chapter two is still source text."]})
        eng.start_cache(doc, "v1", 1, 2)
        job = eng._job
        job.poll_interval = 0.02
        job.wait_timeout = 5
        with open(f"{path}.checkpoint.json", "w", encoding="utf-8") as f:
            f.write('{"last_completed_chapter": 1, "to_chapter": 2}')
        deadline = time.time() + 3
        while job.waiting_chapter != 2 and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(job.waiting_chapter, 2, "job did not wait for ch2")
        converted.set()                      # the translator finished ch2
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["skipped_chapters"], [])
        self.assertEqual(eng.inspect_cache(doc, 2, "v1")["cached"], 1)

    def test_pre_render_gives_up_when_no_translation_job_exists(self):
        """A source-language book (no checkpoint at all) is skipped, not
        waited on forever."""
        from webui import reader

        class _Doc(_FakeBookDoc):
            def __init__(self, texts):
                super().__init__(texts)
                self.path = os.path.join(tempfile.gettempdir(), "nope.epub")

            def chapter_ready(self, n):
                return False

        eng, _stub, _tmp = self._disk_engine()
        eng.start_cache(_Doc({1: ["下车前调戏了一下黄柏涵。"]}), "v1", 1, 1)
        job = eng._job
        job.poll_interval = 0.02
        job.wait_timeout = 5
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["skipped_chapters"], [1])

    def test_pre_render_uses_parallel_engine_instances(self):
        """A long chapter is rendered by several engine instances at once: one
        ONNX session never uses more than ~40% of this CPU."""
        import threading

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_parallel_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        state = {"now": 0, "max": 0, "extra": 0}
        gate = threading.Lock()

        class _Stub:
            sample_rate = 48000

            def add_voice(self, name, path, denoise=False, description=""):
                return name

            def remove_voice(self, name):
                return None

            def infer(self, text, voice=None):
                with gate:
                    state["now"] += 1
                    state["max"] = max(state["max"], state["now"])
                # Give the other instance time to join: on a busy disk the cache
                # writes between renders outlast any short fixed render time.
                deadline = time.time() + 0.5
                while state["max"] < 2 and time.time() < deadline:
                    time.sleep(0.005)
                with gate:
                    state["now"] -= 1
                return _fake_take(text)

        def factory():
            state["extra"] += 1
            return _Stub()

        eng = reader.TTSEngine(cache_dir=tmp)
        eng._tts = _Stub()
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]
        eng.prefetch_workers = 2
        eng._synth_factory = factory      # only extra instances come from here

        texts = [f"Đoạn văn số {i} của chương này, viết đủ dài để thành một mảnh riêng."
                 for i in range(40)]
        doc = _FakeBookDoc({1: texts})
        job = eng.start_cache(doc, "v1", 1, 1)
        self.assertEqual(job["workers"], 2)
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(state["extra"], 1)          # one extra engine built
        self.assertGreaterEqual(state["max"], 2)     # renders really overlapped
        inv = eng.inspect_cache(doc, 1, "v1")
        self.assertEqual(inv["cached"], inv["pieces"])
        self.assertTrue(inv["pieces"] >= len(texts))

        # playback keeps using the warm instance only
        slot = eng.synth_slots(1, "v1")[0]
        self.assertIs(slot.tts, eng._tts)

    def test_the_tts_prerender_starts_before_the_first_chapter_is_translated(self):
        """Pre-rendering follows the translation: it is running while chapters
        are still being produced, not started after the last one."""
        import threading

        order = []
        started = threading.Event()

        class _PreRender:
            def __init__(self, output_path, should_stop, log, voice=None, **_kw):
                order.append(("created", output_path))

            def start(self):
                order.append("start")
                started.set()

            def signal_finished(self):
                order.append("finished")

            def stop(self):
                order.append("stop")

        def fake_translation(_config, progress_cb, **_kwargs):
            self.assertTrue(started.is_set(),
                            "the pre-render must already be running")
            progress_cb("chapter_done", {"chapter_number": 1})
            order.append("chapter1")
            progress_cb("chapter_done", {"chapter_number": 2})
            return {"chapters": 2}

        job = self._run_with_prerender(_PreRender, fake_translation)
        self.assertEqual(job.status, "done")
        self.assertEqual(order[0][0], "created")
        self.assertEqual(order[1], "start")
        self.assertLess(order.index("start"), order.index("chapter1"))
        self.assertIn("finished", order)
        self.assertEqual(order[-1], "stop")

    def test_the_prerender_is_told_when_the_translation_is_over(self):
        """The pool polls a "finished" flag: without it, it would wait forever
        for chapters that will never be written."""
        seen = {}

        class _PreRender:
            def __init__(self, output_path, should_stop, log, voice=None, **_kw):
                seen["finished"] = threading.Event()

            def start(self):
                pass

            def signal_finished(self):
                seen["finished"].set()

            def stop(self):
                seen["stopped"] = True

        import threading

        def fake_translation(_config, progress_cb, **_kwargs):
            self.assertFalse(seen["finished"].is_set())
            progress_cb("chapter_done", {"chapter_number": 1})
            return {"chapters": 1}

        job = self._run_with_prerender(_PreRender, fake_translation)
        self.assertEqual(job.status, "done")
        self.assertTrue(seen["finished"].is_set())
        self.assertTrue(seen["stopped"])

    def test_a_stopped_translation_stops_the_prerender(self):
        from pytb.translator import _TranslationStopped as TranslationStopped

        class _PreRender:
            def __init__(self, *args, **_kw):
                pass

            def start(self):
                pass

            def signal_finished(self):
                pass

            def stop(self):
                pass

        def fake_translation(_config, progress_cb, **_kwargs):
            raise TranslationStopped("stop requested")

        job = self._run_with_prerender(_PreRender, fake_translation)
        self.assertEqual(job.status, "stopped")

    def test_a_failing_prerender_never_fails_the_translation(self):
        class _PreRender:
            def __init__(self, *args, **_kwargs):
                raise RuntimeError("no TTS model here")

        def fake_translation(_config, progress_cb, **_kwargs):
            progress_cb("chapter_done", {"chapter_number": 1})
            return {"chapters": 1}

        job = self._run_with_prerender(_PreRender, fake_translation)
        self.assertEqual(job.status, "done")
        self.assertEqual(job.result, {"chapters": 1})

    def test_auto_workers_scale_with_the_chapter_size(self):
        """0 = auto: a short chapter stays on one engine (no ~9 s load), a
        medium one gets two, a long one three, never more than the machine or
        the caller allows."""
        from webui import reader

        eng, _stub, _tmp = self._disk_engine()
        eng.prefetch_workers = 4                    # caller's upper bound
        doc = _FakeBookDoc({1: ["Một đoạn."]})
        job = None
        eng.start_cache(doc, "v1", 1, 1, workers=0)
        job = eng._job
        self.assertTrue(job.auto)
        self.assertEqual(job.max_workers, 4)
        pick = job._target_workers
        self.assertEqual(pick(reader._PARALLEL_MIN_CHARS - 1), 1)   # short
        self.assertEqual(pick(reader._PARALLEL_MIN_CHARS), 2)       # medium
        self.assertEqual(pick(reader._AUTO_CHARS_FOR_THREE - 1), 2)
        self.assertLessEqual(pick(reader._AUTO_CHARS_FOR_THREE), 3)  # long
        self.assertLessEqual(pick(10 ** 6), reader._AUTO_WORKERS_CAP)
        eng.stop_cache()
        self._wait_job(eng)

        # A fixed number is honoured as asked, however small the chapter.
        eng2, _stub2, _tmp2 = self._disk_engine()
        eng2.start_cache(_FakeBookDoc({1: ["Một đoạn."]}), "v1", 1, 1, workers=2)
        job2 = eng2._job
        self.assertFalse(job2.auto)
        self.assertEqual(job2.max_workers, 2)
        self.assertEqual(job2._target_workers(10), 2)
        eng2.stop_cache()
        self._wait_job(eng2)

    def test_auto_never_exceeds_one_engine_on_a_small_machine(self):
        from webui import reader

        eng, _stub, _tmp = self._disk_engine()
        eng.prefetch_workers = 2
        eng.start_cache(_FakeBookDoc({1: ["Một đoạn."]}), "v1", 1, 1, workers=0)
        job = eng._job
        with mock.patch.object(reader.os, "cpu_count", lambda: 2):
            self.assertEqual(job._target_workers(9999), 1)
        eng.stop_cache()
        self._wait_job(eng)

    def test_short_chapter_stays_on_one_engine(self):
        """A short pre-render never pays the ~9 s extra-engine load."""
        from webui import reader

        eng, stub, _tmp = self._disk_engine()

        def factory():
            raise AssertionError("a second engine must not be built")

        eng._synth_factory = factory
        eng.prefetch_workers = 2
        doc = _FakeBookDoc({1: ["Chương ngắn chỉ có một đoạn."]})
        eng.start_cache(doc, "v1", 1, 1)
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(eng.inspect_cache(doc, 1, "v1")["cached"], 1)

    def test_status_names_the_chapter_and_piece_each_engine_renders(self):
        """The panel must show both engines: chapter *and* paragraph."""
        import threading

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_active_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        seen = []

        class _Stub:
            sample_rate = 48000

            def __init__(self, name):
                self.name = name

            def add_voice(self, name, path, denoise=False, description=""):
                return name

            def remove_voice(self, name):
                return None

            def infer(self, text, voice=None):
                job = eng._job
                if job is not None:
                    with job._plock:
                        seen.append([dict(item) for item in job._active.values()])
                time.sleep(0.02)
                return _fake_take(text)

        build = {"n": 0}

        def factory():
            build["n"] += 1
            return _Stub(f"extra{build['n']}")

        eng = reader.TTSEngine(cache_dir=tmp)
        eng._tts = _Stub("warm")
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]
        eng.prefetch_workers = 2
        eng._synth_factory = factory

        texts = [f"Đoạn số {i} của chương, đủ dài để thành một mảnh riêng biệt."
                 for i in range(40)]
        doc = _FakeBookDoc({1: texts})
        eng.start_cache(doc, "v1", 1, 1)
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)

        # The two engines were visible at the same moment, on the same chapter,
        # on different paragraphs.
        overlapping = [row for row in seen if len(row) >= 2]
        self.assertTrue(overlapping, "both engines never reported at once")
        row = overlapping[0]
        self.assertEqual(sorted(item["slot"] for item in row), [1, 2])
        for item in row:
            self.assertEqual(item["ch"], 1)
            self.assertGreaterEqual(item["piece"], 1)
            self.assertGreaterEqual(item["pieces"], item["piece"])
        self.assertNotEqual(row[0]["piece"], row[1]["piece"])
        self.assertEqual(st["active"], [])         # cleared when the job ends
