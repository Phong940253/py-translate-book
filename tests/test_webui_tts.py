"""Read-aloud API and the disk cache / pre-render behaviour."""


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

from tests.web_support import (  # noqa: F401  (shared fixtures)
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


class TtsTests(WebUITestCase):
    def test_a_cache_miss_never_walks_the_store(self):
        """A pre-render misses on every new paragraph. Scanning 4600 files per
        miss (~3 s, under the lock the panel needs) is what made chapter 232
        look stuck; the sqlite manifest answers a miss with one index seek."""
        eng, _stub, _tmp = self._disk_engine()
        disk = eng.disk
        walks = {"n": 0}
        real = os.walk

        def counting(*args, **kwargs):
            walks["n"] += 1
            return real(*args, **kwargs)

        disk.warm_index()                # once, ever (migration is a no-op now)
        before = walks["n"]
        with mock.patch("webui.reader.os.walk", counting):
            for index in range(50):
                self.assertFalse(
                    disk.has_item("v1", f"đoạn {index}", 1, refresh=False))
                self.assertFalse(disk.has_item("v1", f"đoạn lạ {index}", 1))
        self.assertEqual(walks["n"], before)   # no scan on the read path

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

            def infer(self, text, voice=None):
                with gate:
                    state["now"] += 1
                    state["max"] = max(state["max"], state["now"])
                time.sleep(0.02)
                with gate:
                    state["now"] -= 1
                return [0.05] * 4800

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

    def test_split_for_tts_cuts_at_sentences_and_clauses(self):
        from webui import reader
        # the pre-c47d63c cut, restored after an A/B of rendered WAVs picked it
        # as the original voice: every clause becomes its own infer() call, so
        # the model resets its intonation the way the listener remembers
        text = "Nghe thấy câu này, Tào Sảng cười, chối phắt: “Làm sao có thể chứ?”"
        self.assertEqual(reader.split_for_tts(text),
                         ["Nghe thấy câu này,", "Tào Sảng cười,",
                          "chối phắt:", "“Làm sao có thể chứ?”"])
        self.assertEqual(reader.split_for_tts("Ừ. Đúng vậy. Không nói gì."),
                         ["Ừ.", "Đúng vậy.", "Không nói gì."])
        # a lone sentence has nothing to cut — it stays as-is
        self.assertEqual(reader.split_for_tts("Ừ."), ["Ừ."])

    def test_split_for_tts_long_clause_runs_cut_at_spaces(self):
        from webui import reader
        clause = "một hai ba bốn năm sáu bảy tám chín mười mười một"
        text = ", ".join([clause] * 5) + "."
        self.assertGreater(len(text), reader._CHUNK_CHARS)
        parts = reader.split_for_tts(text)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p) <= reader._CHUNK_CHARS for p in parts))
        # clause pieces keep their trailing comma, joined they rebuild the text
        self.assertTrue(parts[0].endswith(","))
        self.assertEqual(" ".join(parts), reader._collapse(text))

    def test_split_for_tts_respects_the_char_limit(self):
        from webui import reader
        long_text = ("Một câu dài. " * 60).strip()
        parts = reader.split_for_tts(long_text)
        self.assertTrue(parts)
        self.assertTrue(all(len(p) <= reader._CHUNK_CHARS for p in parts))
        self.assertEqual(" ".join(parts).replace(" .", "."), long_text)
        self.assertEqual(reader.split_for_tts("   "), [])

    def test_split_for_tts_seg_offsets_slice_the_collapsed_text(self):
        from webui import reader
        cases = [
            "Một câu ngắn. Câu thứ hai! Câu thứ ba?",
            ("Một câu dài. " * 60).strip(),
            "  khoảng   trắng   giữa  các   từ  ",
            "x" * (reader._CHUNK_CHARS * 2 + 37),   # forced mid-piece cuts
            "clause one, clause two; clause three.",
        ]
        for text in cases:
            collapsed = reader._collapse(text)
            segs = reader.split_for_tts_seg(text)
            pieces = reader.split_for_tts(text)
            self.assertEqual([p for p, _s, _e in segs], pieces, text[:40])
            last_end = 0
            for piece, s, e in segs:
                self.assertEqual(collapsed[s:e], piece, (text[:40], s, e))
                self.assertGreaterEqual(s, last_end)
                self.assertGreater(e, s)
                last_end = e
        self.assertEqual(reader.split_for_tts_seg("   "), [])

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

            def infer(self, text, voice=None):
                job = eng._job
                if job is not None:
                    with job._plock:
                        seen.append([dict(item) for item in job._active.values()])
                time.sleep(0.02)
                return [0.05] * 4800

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

    def test_the_chapter_listing_is_an_index_query(self):
        """The panel polls this every second; it must not walk the store."""
        eng, _stub, _tmp = self._disk_engine()
        doc = _FakeBookDoc({1: ["Một đoạn."]})
        eng.start_cache(doc, "v1", 1, 1, book="b.epub")
        self.assertEqual(self._wait_job(eng)["state"], "done")

        walks = {"n": 0}
        real = os.walk

        def counting(*args, **kwargs):
            walks["n"] += 1
            return real(*args, **kwargs)

        with mock.patch("webui.reader.os.walk", counting):
            first = eng.disk.cached_chapters("b.epub", "v1")
            second = eng.disk.cached_chapters("b.epub", "v1")
            stats = eng.disk.stats()
        self.assertEqual(walks["n"], 0)      # no walk at all
        self.assertEqual(first, second)
        self.assertTrue(first)
        self.assertEqual(stats["files"], 2)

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

    def test_tts_503_when_engine_not_ready(self):
        from webui import reader
        with mock.patch.object(reader.ENGINE, "ensure_warm"), \
                mock.patch.object(reader.ENGINE, "synthesize",
                                  side_effect=RuntimeError("tts not ready (state=idle)")):
            r = self.client.post("/api/tts", json={"text": "Xin chào"})
        self.assertEqual(r.status_code, 503)
        self.assertIn("not ready", r.get_json()["error"])

    def test_tts_cache_endpoints(self):
        from webui import reader

        path = self._reader_epub()
        with self._warm_noop():
            r = self.client.get("/api/tts/cache/inspect?path=%s&ch=1&voice=v1" % path)
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(data["ch"], 1)
        self.assertEqual(data["voice"], "v1")   # engine not loaded → kept as-is
        self.assertGreaterEqual(data["pieces"], 1)
        self.assertEqual(data["cached"], 0)
        self.assertIn("disk", data)
        self.assertIn("job", data)

        with self._warm_noop():
            r = self.client.get("/api/tts/cache/inspect?path=%s&ch=99" % path)
        self.assertEqual(r.status_code, 400)

        # start: model not ready → 503 with state, no job created. The state is
        # pinned: a warm-up started by an earlier test may still be running,
        # and this must not depend on how fast the suite got here.
        with self._warm_noop(),                 mock.patch.object(reader.ENGINE, "state", "loading"):
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "chapters": 1})
        self.assertEqual(r.status_code, 503)

        # bad payloads
        r = self.client.post("/api/tts/cache/start", json={"path": path, "ch": "x"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/tts/cache/start",
                             json={"path": path, "ch": 1, "voice": 42})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/tts/cache/start", json={"path": "nope.epub"})
        self.assertEqual(r.status_code, 400)
        # engine count: 0 = auto, 1..4 = fixed, anything else rejected
        for bad in ("x", -1, 5):
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "workers": bad})
            self.assertEqual(r.status_code, 400, bad)

        job = {"state": "running", "ch_now": 1, "chapters": 2,
               "pieces_done": 3, "pieces_total": 9, "chars_done": 30,
               "chars_total": 90, "eta": 5, "book": os.path.basename(path)}
        with self._warm_noop(), \
                mock.patch.object(reader.ENGINE, "start_cache",
                                  return_value=job) as start:
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1,
                                       "chapters": 999, "voice": "v1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["job"]["state"], "running")
        # chapters clamped to the end of the book; voice + book forwarded
        self.assertEqual(start.call_args.args[1:4], ("v1", 1, 1))
        self.assertEqual(start.call_args.kwargs["book"], os.path.basename(path))
        self.assertIsNone(start.call_args.kwargs["workers"])   # not asked → default

        with self._warm_noop(),                 mock.patch.object(reader.ENGINE, "start_cache",
                                  return_value=job) as start:
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "workers": 0})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(start.call_args.kwargs["workers"], 0)     # auto
        with self._warm_noop(),                 mock.patch.object(reader.ENGINE, "start_cache",
                                  return_value=job) as start:
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "workers": "3"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(start.call_args.kwargs["workers"], 3)     # numeric string ok

        # busy → 409
        with self._warm_noop(), \
                mock.patch.object(reader.ENGINE, "start_cache",
                                  side_effect=ValueError("busy")):
            r = self.client.post("/api/tts/cache/start", json={"path": path, "ch": 1})
        self.assertEqual(r.status_code, 409)

        # nothing is validated before the job starts: an untranslated range is
        # accepted and the job waits/skips chapter by chapter
        with self._warm_noop(), \
                mock.patch.object(reader.ENGINE, "start_cache",
                                  return_value=dict(job, waiting_chapter=2,
                                                    skipped_chapters=[])) as start:
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "chapters": 1})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["job"]["waiting_chapter"], 2)
        self.assertNotIn("require_translated", start.call_args.kwargs)

        # status + stop + clear (mocked: never touch the real cache dir)
        with mock.patch.object(reader.ENGINE, "cache_status",
                               return_value={"job": job,
                                             "disk": {"files": 4, "bytes": 2048}}):
            r = self.client.get("/api/tts/cache/status")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["disk"]["files"], 4)

        stopped = dict(job, state="stopped")
        with mock.patch.object(reader.ENGINE, "stop_cache",
                               return_value={"job": stopped,
                                             "disk": {"files": 4, "bytes": 2048}}):
            r = self.client.post("/api/tts/cache/stop")
        self.assertEqual(r.get_json()["job"]["state"], "stopped")

        with mock.patch.object(reader.ENGINE, "clear_cache",
                               return_value={"job": None,
                                             "disk": {"files": 0, "bytes": 0}}):
            r = self.client.post("/api/tts/cache/clear")
        self.assertEqual(r.get_json()["disk"]["files"], 0)
        with mock.patch.object(reader.ENGINE, "clear_cache",
                               side_effect=ValueError("busy")):
            r = self.client.post("/api/tts/cache/clear")
        self.assertEqual(r.status_code, 409)

        # per-chapter delete: the reader panel manages single chapters
        deleted = {"ch": 2, "deleted": True, "bytes": 1024, "chapters": [],
                   "job": None, "disk": {"files": 2, "bytes": 1024}}
        with mock.patch.object(reader.ENGINE, "delete_cached_chapter",
                               return_value=dict(deleted)) as delete:
            r = self.client.post("/api/tts/cache/delete",
                                 json={"path": path, "ch": 2, "voice": "v1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["deleted"], True)
        self.assertEqual(delete.call_args.args[1], 2)
        self.assertEqual(delete.call_args.args[2], "v1")

        with mock.patch.object(reader.ENGINE, "delete_cached_chapter",
                               side_effect=ValueError("chapter 9 out of range")):
            r = self.client.post("/api/tts/cache/delete",
                                 json={"path": path, "ch": 9})
        self.assertEqual(r.status_code, 400)
        self.assertIn("out of range", r.get_json()["error"])

        r = self.client.post("/api/tts/cache/delete",
                             json={"path": path, "ch": "abc"})
        self.assertEqual(r.status_code, 400)

        # the old budget endpoint is gone — the cache is uncapped on purpose
        r = self.client.post("/api/tts/cache/limit",
                             json={"max_bytes": 1024})
        self.assertEqual(r.status_code, 404)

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
                return [0.05] * 4800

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

    def test_tts_disk_cache_bundles_one_pair_per_chapter(self):
        """A whole chapter costs ONE audio file + ONE index, appended as
        paragraphs are rendered — not one file per paragraph or piece."""
        from webui import reader

        def listing():
            # the sqlite manifest lives in the same directory; count bundles
            return sorted(os.path.join(d, n)
                          for d, _s, ns in os.walk(tmp) for n in ns
                          if n.endswith((".mp3", ".json")))

        eng, stub, tmp = self._disk_engine()
        eng.note_chapter("book.epub", 1)
        texts = ["Đoạn một đủ dài để tách thành mảnh riêng.",
                 "Đoạn hai cũng thế, dài vừa đủ cho một mảnh."]
        for t in texts:
            eng.synthesize(t, voice="v1")

        files = listing()
        self.assertEqual(len(files), 2)                   # one pair, not four
        mp3 = [f for f in files if f.endswith(".mp3")]
        self.assertEqual(len(mp3), 1)
        self.assertEqual(len([f for f in files if f.endswith(".json")]), 1)
        self.assertGreater(os.path.getsize(mp3[0]), 0)

        # a second chapter gets its own pair
        eng.note_chapter("book.epub", 2)
        eng.synthesize("Chương hai một đoạn ngắn.", voice="v1")
        self.assertEqual(len(listing()), 4)

        # both paragraphs stream back from disk on a fresh engine
        eng2, stub2, _ = self._disk_engine(tmp=tmp)
        for t in texts:
            frames = list(eng2.synthesize_stream(t, voice="v1"))
            self.assertEqual(len(frames), len(reader.split_for_tts(t)))
        self.assertEqual(stub2.calls, [])

        # a new paragraph for the same chapter is appended to the existing
        # pair (still four files) and served on the next read
        eng2.note_chapter("book.epub", 1)
        extra = "Đoạn mới thêm vào chương một."
        eng2.synthesize(extra, voice="v1")
        self.assertTrue(stub2.calls)                      # rendered once, live
        self.assertEqual(len(listing()), 4)
        eng3, stub3, _ = self._disk_engine(tmp=tmp)
        eng3.synthesize(extra, voice="v1")
        self.assertEqual(stub3.calls, [])

    def test_tts_disk_cache_mp3_quality_keeps_sibilants_clean(self):
        """Regression for the ~58 kbps cache that sounded gritty ("rè").

        The old 0.5 encoder setting lost high-frequency detail on speech.
        A speech-like signal must survive the disk round-trip with both a
        sane bitrate and enough waveform fidelity; otherwise the cache is
        audibly worse than the same render played live.
        """
        import numpy as np

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_cache_quality_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cache = reader.TTSChapterCache(tmp)

        sr = 48000
        t = np.arange(sr, dtype=np.float32) / sr
        rng = np.random.default_rng(1234)
        voiced = (0.30 * np.sin(2 * np.pi * 180 * t)
                  + 0.20 * np.sin(2 * np.pi * 700 * t)
                  + 0.10 * np.sin(2 * np.pi * 3200 * t))
        # A little broadband noise stands in for fricatives/sibilants, the
        # part of speech MP3 at 58 kbps smeared into a gritty edge.
        noise = rng.standard_normal(sr).astype(np.float32) * 0.03
        envelope = 0.55 + 0.45 * np.sin(2 * np.pi * 2.5 * t)
        samples = ((voiced + noise) * envelope * 0.6).astype(np.float32)

        text = "Kiểm tra chất lượng âm thanh."
        pieces = [(text, 0, len(text))]
        self.assertTrue(cache.put_item(
            "v1", "book.epub", 1, text, pieces, [samples], sr))

        path = cache._base("v1", "book.epub", 1) + ".mp3"
        bitrate = os.path.getsize(path) * 8 / (len(samples) / sr)
        self.assertGreaterEqual(
            bitrate, 100_000,
            f"TTS cache bitrate {bitrate / 1000:.1f} kbps is too low; "
            "the old 58 kbps setting was audible as rè")

        got = cache.get_item("v1", reader._collapse(text), len(pieces))
        self.assertIsNotNone(got)
        decoded = np.concatenate(got)
        n = min(len(samples), len(decoded))
        err = samples[:n] - decoded[:n]
        snr = 10 * np.log10(
            float(np.sum(samples[:n] ** 2))
            / max(float(np.sum(err ** 2)), 1e-12))
        self.assertGreater(
            snr, 23.0,
            f"TTS cache SNR {snr:.1f} dB is too low; compression is audible")

    def test_tts_disk_cache_off_without_a_dir(self):
        from webui import reader

        eng = reader.TTSEngine()
        self.assertIsNone(eng.disk)

        class _Stub:
            sample_rate = 48000

            def infer(self, text, voice=None):
                return [0.05] * 4800

        eng._tts = _Stub()
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]
        wav, _ = eng.synthesize("Xin chào.")
        self.assertTrue(wav.startswith(b"RIFF"))

    def test_tts_disk_cache_prunes_legacy_wav_pieces(self):
        eng, _stub, tmp = self._disk_engine()
        legacy = os.path.join(tmp, "ab", "deadbeef.wav")
        os.makedirs(os.path.dirname(legacy), exist_ok=True)
        with open(legacy, "wb") as f:
            f.write(b"RIFF-old-format")
        st = eng.disk.stats()
        self.assertEqual((st["files"], st["bytes"]), (0, 0))
        self.assertFalse(os.path.exists(legacy))

    def test_tts_disk_cache_read_through_and_inventory(self):
        from webui import reader

        text = "Xin chào thế giới. Một câu thứ hai ở đây."
        eng, stub, tmp = self._disk_engine()
        eng.note_chapter("book.epub", 1)   # what the reader page tells the engine
        wav1, segs1 = eng.synthesize(text, voice="v1")
        self.assertEqual(len(stub.calls), len(reader.split_for_tts(text)))
        self.assertTrue(wav1.startswith(b"RIFF"))
        self.assertGreater(eng.disk.stats()["bytes"], 0)

        # a fresh engine over the same dir never touches the model
        eng2, stub2, _ = self._disk_engine(tmp=tmp)
        wav2, segs2 = eng2.synthesize(text, voice="v1")
        self.assertEqual(stub2.calls, [])                 # served from disk
        self.assertEqual(len(wav2), len(wav1))
        self.assertEqual(segs2, segs1)

        # streaming playback serves the same bundle without the model
        frames = list(eng2.synthesize_stream(text, voice="v1"))
        pieces = reader.split_for_tts_seg(text)
        self.assertEqual(stub2.calls, [])
        self.assertEqual(len(frames), len(pieces))
        self.assertFalse(frames[-1][0]["final"] is False)
        for idx, (header, payload) in enumerate(frames):
            self.assertEqual(header["i"], idx)
            self.assertEqual((header["s"], header["e"]),
                             (pieces[idx][1], pieces[idx][2]))
            self.assertGreater(header["d"], 0)
            self.assertTrue(payload.startswith(b"RIFF"))

        # inventory: planning matches playback; all pieces counted cached
        doc = _FakeBookDoc({1: [text]})
        inv = eng.inspect_cache(doc, 1, "v1")
        self.assertEqual(inv["pieces"], len(reader.split_for_tts(text)))
        self.assertEqual(inv["cached"], inv["pieces"])
        self.assertEqual(inv["chars"], inv["cached_chars"])
        # unknown voice falls back to the default (same file set)
        inv2 = eng.inspect_cache(doc, 1, "khong-co-giong-nay")
        self.assertEqual(inv2["voice"], "v1")
        self.assertEqual(inv2["cached"], inv2["pieces"])
        # a different voice is a different key space
        eng.voices.append({"id": "v2", "label": "v2"})
        self.assertEqual(eng.inspect_cache(doc, 1, "v2")["cached"], 0)

        # clear wipes the store
        eng.clear_cache()
        disk = eng.disk.stats()
        self.assertEqual((disk["files"], disk["bytes"]), (0, 0))

    def test_tts_disk_cache_rejects_duplicate_audio(self):
        """An older pre-render of ch152 stored both copies; reading it must
        miss, re-render, and replace the hash entry instead of replaying it."""
        import numpy as np

        from webui import reader

        text = "“Đi thôi, đi tắm thôi.”"
        pieces = reader.split_for_tts_seg(text)
        eng, _stub, tmp = self._disk_engine()
        # ch152's measured duplicate: 1.44 s for "Đi thôi," and 1.84 s for
        # "đi tắm thôi.”" — exactly the old free-running two-copy render.
        samples = [
            np.full(int(48000 * 1.44), 0.05, dtype=np.float32),
            np.full(int(48000 * 1.84), 0.05, dtype=np.float32),
        ]
        # A store written before the guard existed: bundle files only, no
        # manifest yet, and an entry with no "ok" marker.
        base = eng.disk._base("v1", "book.epub", 152)
        os.makedirs(os.path.dirname(base), exist_ok=True)
        total = sum(len(x) for x in samples)
        with open(base + ".mp3", "wb") as fh:
            fh.write(bytes(total))
        with open(base + ".json", "w", encoding="utf-8") as fh:
            json.dump({"v": reader._CACHE_VER, "voice": "v1",
                       "book": "book.epub", "ch": 152, "sr": 48000,
                       "items": {hashlib.sha1(text.encode("utf-8")).hexdigest(): {
                           "off": 0, "len": total,
                           "parts": [[p[1], p[2], len(x)]
                                     for p, x in zip(pieces, samples)]}}},
                      fh)

        # The bad entry is found but rejected: has_item/get_item both miss,
        # and the manifest forgets it so put_item can append a fix.
        eng2, stub2, _ = self._disk_engine(tmp=tmp)
        self.assertFalse(eng2.disk.has_item("v1", text, len(pieces)))
        self.assertIsNone(eng2.disk.get_item("v1", text, len(pieces)))

        eng2.note_chapter("book.epub", 152)
        wav, _segs = eng2.synthesize(text, voice="v1")
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertEqual(len(stub2.calls), len(pieces))  # re-rendered

        # the fresh entry wins on the next process too
        eng3, stub3, _ = self._disk_engine(tmp=tmp)
        self.assertTrue(eng3.disk.has_item("v1", text, len(pieces)))
        eng3.synthesize(text, voice="v1")
        self.assertEqual(stub3.calls, [])

    def test_tts_disk_cache_skips_silence_and_heals_corruption(self):
        from webui import reader

        eng, stub, tmp = self._disk_engine()
        eng.note_chapter("book.epub", 1)

        # a lone "？" never reaches the model → silence, nothing on disk
        wav, _ = eng.synthesize("？", voice="v1")
        self.assertEqual(stub.calls, [])
        self.assertEqual(eng.disk.stats()["files"], 0)

        # model comes back empty (unreadable paragraph) → silence too
        class _EmptyStub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                return []

        eng._tts = _EmptyStub()
        wav2, _ = eng.synthesize("全班掌声热烈。", voice="v1")
        self.assertTrue(wav2.startswith(b"RIFF"))
        self.assertEqual(eng.disk.stats()["files"], 0)

        # a torn audio file reads as a miss and is replaced by the fresh render
        text = "Chỉ một câu ngắn."
        eng3, stub3, _ = self._disk_engine(tmp=tmp)
        eng3.note_chapter("book.epub", 1)
        eng3.synthesize(text, voice="v1")
        path = eng3.disk._base("v1", "book.epub", 1) + ".mp3"
        with open(path, "wb") as f:
            f.write(b"RIFFgarbage")
        eng4, stub4, _ = self._disk_engine(tmp=tmp)
        eng4.note_chapter("book.epub", 1)
        wav4, _ = eng4.synthesize(text, voice="v1")
        self.assertEqual(len(stub4.calls), 1)             # corrupt → re-rendered
        self.assertTrue(wav4.startswith(b"RIFF"))
        self.assertIsNotNone(eng4.disk.get_item(
            "v1", reader._collapse(text), len(reader.split_for_tts(text))))

    def test_tts_disk_cache_stores_compressed_audio(self):
        import soundfile as sf

        from webui import reader

        eng, _stub, _tmp = self._disk_engine(stamp=0.5)
        eng.note_chapter("book.epub", 1)
        text = "Một câu đủ dài để kiểm tra nén."
        eng.synthesize(text, voice="v1")
        path = eng.disk._base("v1", "book.epub", 1) + ".mp3"
        self.assertTrue(os.path.isfile(path))
        # 0.5 s of float32 samples is ~96 KB in RAM; the on-disk copy is a
        # small fraction of that (MP3, not PCM/WAV).
        raw = 48000 * 0.5 * 4 * len(reader.split_for_tts(text))
        self.assertLess(os.path.getsize(path), raw * 0.5)
        samples, sr = sf.read(path, dtype="float32")
        self.assertEqual(sr, 48000)
        self.assertAlmostEqual(len(samples) / 48000, 0.5, delta=0.1)
        got = eng.disk.get_item("v1", reader._collapse(text),
                                len(reader.split_for_tts(text)))
        self.assertIsNotNone(got)                          # decodes for playback
        self.assertTrue(all(len(chunk) > 0 for chunk in got))

    def test_tts_engine_resynthesizes_a_piece_that_overruns(self):
        from webui import reader

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append((text, max_new_frames))
                # an uncapped short phrase free-runs (≈3 s for 11 chars);
                # the capped retry comes back clean (≈0.4 s). Every other
                # piece is clean on the first render.
                secs = (3.0 if text == "Một hai ba." and max_new_frames is None
                        else 0.4)
                return [0.0] * int(48000 * secs)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize("Một hai ba.", voice="Hải Đăng")
        # suspect overrun → one retry, with the tight short-clause cap
        self.assertEqual(stub.calls, [
            ("Một hai ba.", None),
            ("Một hai ba.", reader._retry_frame_cap("Một hai ba.")),
        ])
        expected = reader._to_wav([[0.0] * int(48000 * 0.4)], 48000)
        self.assertEqual(wav, expected)        # the clean sample wins

        # a clean render is never re-synthesized (2 calls → 3, no 4th)
        eng.synthesize("Một câu khác hẳn.", voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 3)

    def test_tts_engine_silences_text_it_cannot_read(self):
        from webui import reader

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                # the phonemizer yields no phonemes for Chinese or for
                # punctuation-only text like a lone "？"
                if (any("㐀" <= c <= "鿿" for c in text)
                        or not any(c.isalpha() for c in text)):
                    return []
                return [0.0] * 4800

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        import io
        import wave

        def dur(wav_bytes):
            with wave.open(io.BytesIO(wav_bytes)) as wf:
                return wf.getnframes() / wf.getframerate()

        # a lone full-width "？": nothing to pronounce → never reaches the
        # model, goes straight to the silence floor
        wav, segs = eng.synthesize("？", voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 0)
        self.assertGreaterEqual(dur(wav), reader._SILENCE_MIN)
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertEqual(len(segs), 1)

        # "……" phonemizes to a lone "." token that the model would turn
        # into junk speech (heard as Chinese-sounding gibberish) → pause
        wav_e, segs_e = eng.synthesize("……", voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 0)
        self.assertGreaterEqual(dur(wav_e), reader._SILENCE_MIN)
        self.assertEqual(len(segs_e), 1)

        # an untranslated paragraph: the model IS asked, comes back empty,
        # and the piece becomes silence at reading pace with segs intact
        text = "全班掌声热烈。"
        wav2, segs2 = eng.synthesize(text, voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 1)
        expected = max(len(text) * reader._SILENCE_SEC_PER_CHAR,
                       reader._SILENCE_MIN)
        self.assertAlmostEqual(dur(wav2), expected, places=3)
        s, e, t = segs2[0]
        self.assertEqual(text[s:e], text)
        self.assertEqual(t, 0.0)

        # the empty-output path must not trigger an extra-copy retry loop
        # (no second infer call for unpronounceable text)
        self.assertEqual(len(stub.calls), 1)

    def test_tts_engine_streams_pieces_as_they_render(self):
        from webui import reader

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                if any("㐀" <= c <= "鿿" for c in text):
                    return []
                return [0.0] * int(48000 * 0.3)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]

        text = ("Câu đầu tiên đọc đủ rõ ràng để làm một mảnh riêng. "
                "Câu thứ hai cũng dài đủ để đứng riêng một mảnh. Hết.")
        pieces = reader.split_for_tts_seg(text)
        self.assertGreater(len(pieces), 1)   # long sentences stay separate

        import io
        import wave

        def dur(wav_bytes):
            with wave.open(io.BytesIO(wav_bytes)) as wf:
                return wf.getnframes() / wf.getframerate()

        out = list(eng.synthesize_stream(text, voice="v1"))
        self.assertEqual(len(out), len(pieces))
        n = len(pieces)
        for idx, ((part, s, e), (hdr, wav)) in enumerate(zip(pieces, out)):
            self.assertEqual(hdr["i"], idx)
            self.assertEqual((hdr["s"], hdr["e"]), (s, e))
            self.assertEqual(text[s:e], part)
            self.assertEqual(hdr["final"], idx == n - 1)
            self.assertEqual(hdr["sr"], 48000)
            self.assertTrue(wav.startswith(b"RIFF"))
            self.assertAlmostEqual(hdr["d"], 0.3, places=2)
            self.assertAlmostEqual(dur(wav), 0.3, places=2)
        self.assertFalse(out[0][0]["final"])
        self.assertTrue(out[-1][0]["final"])

        # a piece the model cannot read arrives as proportional silence
        # instead of a 0-frame WAV the browser could not decode
        out_q = list(eng.synthesize_stream("？", voice="v1"))
        self.assertEqual(len(out_q), 1)
        self.assertGreaterEqual(dur(out_q[0][1]), reader._SILENCE_MIN)

        # piece cache: the repeat above already covered it — no new renders
        calls_before = len(stub.calls)
        out2 = list(eng.synthesize_stream(text, voice="v1"))
        self.assertEqual(len(out2), n)
        self.assertEqual(len(stub.calls), calls_before)

        # the classic endpoint keeps its (wav, segs) contract
        wav2, segs = eng.synthesize(text, voice="v1")
        self.assertTrue(wav2.startswith(b"RIFF"))
        self.assertEqual(len(segs), n)
        self.assertEqual(len(stub.calls), calls_before)  # pieces shared

    def test_tts_engine_synthesizes_with_a_stub_model(self):
        from webui import reader

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append((text, voice))
                return [0.0] * 480

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, segs = eng.synthesize("Một hai ba.", voice="khong-ton-tai")
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertEqual(stub.calls[-1][1], "Hải Đăng")  # unknown voice → default
        # segs: [start, end, t] rows over the collapsed text, time ascending
        self.assertEqual(len(segs), 1)
        s, e, t = segs[0]
        self.assertEqual(("Một hai ba."[s:e]), "Một hai ba.")
        self.assertEqual(t, 0.0)

        wav2, _ = eng.synthesize("Một.", voice="Hải Đăng")
        self.assertEqual(stub.calls[-1][1], "Hải Đăng")

        # synthesis LRU: an identical repeat must not hit the model again
        calls_before = len(stub.calls)
        wav3, segs3 = eng.synthesize("Một hai ba.", voice="khong-ton-tai")
        self.assertEqual(len(stub.calls), calls_before)
        self.assertEqual(wav3, wav)
        self.assertEqual(segs3, segs)

        # Defensive clamp: an over-long request must not reach the model whole.
        eng.synthesize("x" * (reader.MAX_TEXT + 500), voice="Hải Đăng")
        self.assertLessEqual(max(len(t) for t, _ in stub.calls), reader.MAX_TEXT)

        with self.assertRaises(RuntimeError):
            reader.TTSEngine().synthesize("chưa sẵn sàng")

    def test_tts_guard_flags_only_overrun_audio(self):
        from webui import reader

        # the real chap_0323 case: 31-char piece, normal ≈1.7–1.9 s,
        # a free-running third copy lands at ≈2.4–2.7 s
        shout = '"Giáo quan tới! Giáo quan tới!"'
        self.assertEqual(len(shout), 31)
        self.assertTrue(reader._suspects_extra_copy(shout, 2.64))
        self.assertTrue(reader._suspects_extra_copy(shout, 2.40))
        self.assertFalse(reader._suspects_extra_copy(shout, 1.84))
        self.assertFalse(reader._suspects_extra_copy(shout, 2.08))

        # 13-char phrase: normal ≈0.93 s stays quiet, a doubled read trips
        self.assertFalse(reader._suspects_extra_copy("Giáo quan tới!", 0.96))
        self.assertTrue(reader._suspects_extra_copy("Giáo quan tới!", 1.92))

        # long pieces: normal ~0.05 s/char never trips; +1.5 s overrun does
        normal64 = 'Giáo quan nhíu mày: "Cậu xem mấy ký túc xá khác còn trống không?'
        self.assertEqual(len(normal64), 64)
        self.assertFalse(reader._suspects_extra_copy(normal64, 3.36))
        self.assertTrue(reader._suspects_extra_copy(normal64, 5.10))

        # floor protects tiny pieces; a doubled short stub still trips
        self.assertFalse(reader._suspects_extra_copy("Ừ.", 0.6))
        self.assertTrue(reader._suspects_extra_copy("Ừ.", 1.2))
        self.assertFalse(reader._suspects_extra_copy("", 0.0))

    def test_tts_rejects_bad_payload(self):
        from webui import reader
        with mock.patch.object(reader.ENGINE, "ensure_warm"):
            r = self.client.post("/api/tts", json={"text": ""})
            self.assertEqual(r.status_code, 400)
            self.assertIn("error", r.get_json())

            r = self.client.post("/api/tts", json={"text": "x" * (reader.MAX_TEXT + 1)})
            self.assertEqual(r.status_code, 400)

            r = self.client.post("/api/tts", json={"text": "ok", "voice": 42})
            self.assertEqual(r.status_code, 400)

    def test_tts_returns_wav_when_engine_ready(self):
        from webui import reader
        wav = b"RIFF0000WAVEfake"
        segs = [[0, 9, 0.0], [10, 18, 1.25]]
        with mock.patch.object(reader.ENGINE, "ensure_warm"), \
                mock.patch.object(reader.ENGINE, "synthesize", return_value=(wav, segs)) as syn:
            r = self.client.post("/api/tts", json={"text": "Xin chào", "voice": "v1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "audio/wav")
        self.assertEqual(r.get_data(), wav)
        syn.assert_called_once_with("Xin chào", "v1")
        # sentence timing rides along for the client's sentence highlight
        self.assertEqual(json.loads(r.headers["X-TTS-Segs"]), segs)

    def test_tts_short_piece_retry_caps_the_free_running_copy(self):
        """The ch152 bug: "Đi thôi." was rendered twice by the model."""
        from webui import reader

        self.assertEqual(reader._retry_frame_cap("“Đi thôi,"), 10)
        self.assertEqual(reader._retry_frame_cap("đi tắm thôi.”"), 12)
        self.assertIsNone(reader._retry_frame_cap(
            "một hai ba bốn năm sáu bảy"))

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                # 1.44 s is the real measured duplicate for this phrase;
                # capping at 10 frames gives the single clean copy.
                secs = 1.44 if max_new_frames is None else 0.72
                return [0.0] * int(48000 * secs)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize("“Đi thôi,”", voice="Hải Đăng")
        self.assertEqual(stub.calls, [None, 10])
        expected = reader._to_wav([[0.0] * int(48000 * 0.72)], 48000)
        self.assertEqual(wav, expected)

    def test_tts_stream_frames_and_errors(self):
        import struct
        from webui import reader

        def frames(data):
            """uint32be hdrLen | JSON hdr | uint32be wavLen | wav — per piece."""
            out, off = [], 0
            while off < len(data):
                hl = struct.unpack(">I", data[off:off + 4])[0]
                off += 4
                hdr = json.loads(data[off:off + hl])
                off += hl
                wl = struct.unpack(">I", data[off:off + 4])[0]
                off += 4
                out.append((hdr, data[off:off + wl]))
                off += wl
            return out

        with mock.patch.object(reader.ENGINE, "ensure_warm"):
            # validation mirrors /api/tts — bad payloads never stream
            self.assertEqual(
                self.client.post("/api/tts/stream", json={"text": ""}).status_code, 400)
            self.assertEqual(
                self.client.post("/api/tts/stream",
                                 json={"text": "x" * (reader.MAX_TEXT + 1)}).status_code, 400)
            self.assertEqual(
                self.client.post("/api/tts/stream", json={"text": "ok", "voice": 42}).status_code, 400)

            # engine not ready → 503 with the readable error, before any frame
            with mock.patch.object(reader.ENGINE, "synthesize_stream",
                                   side_effect=RuntimeError("tts not ready (state=idle)")):
                r = self.client.post("/api/tts/stream", json={"text": "Xin chào"})
                self.assertEqual(r.status_code, 503)
                self.assertIn("not ready", r.get_json()["error"])

            # ready → one framed piece after another, `final` on the last one
            def fake_stream(text, voice=None):
                yield {"i": 0, "s": 0, "e": 5, "d": 0.5, "sr": 48000,
                       "final": False}, b"RIFFaaaa"
                yield {"i": 1, "s": 6, "e": 11, "d": 0.4, "sr": 48000,
                       "final": True}, b"RIFFbbbb"

            with mock.patch.object(reader.ENGINE, "synthesize_stream",
                                   side_effect=fake_stream) as syn:
                r = self.client.post("/api/tts/stream",
                                     json={"text": "Xin chào bạn", "voice": "v1"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.mimetype, "application/octet-stream")
            got = frames(r.get_data())
            self.assertEqual([h["i"] for h, _ in got], [0, 1])
            self.assertEqual([w for _, w in got], [b"RIFFaaaa", b"RIFFbbbb"])
            self.assertFalse(got[0][0]["final"])
            self.assertTrue(got[1][0]["final"])
            syn.assert_called_once_with("Xin chào bạn", "v1")

            # a mid-stream crash reaches the client as an error frame,
            # not as a dead connection with half a paragraph
            def boom(text, voice=None):
                yield {"i": 0, "s": 0, "e": 3, "d": 0.2, "sr": 48000,
                       "final": False}, b"RIFFaaaa"
                raise RuntimeError("engine died")

            with mock.patch.object(reader.ENGINE, "synthesize_stream",
                                   side_effect=boom):
                r = self.client.post("/api/tts/stream", json={"text": "Xin chào"})
            self.assertEqual(r.status_code, 200)   # headers already sent
            got = frames(r.get_data())
            self.assertEqual(len(got), 2)
            self.assertIn("engine died", got[1][0]["error"])
            self.assertEqual(got[1][1], b"")

    def test_tts_stream_write_through_follows_open_chapter(self):
        """Loading a chapter sets the write-through target: streaming its
        paragraphs bundles one audio+index pair per chapter, and a second
        listen replays them with zero model calls."""
        import struct

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_writethrough_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                return [0.05] * 4800

        def frame_count(data):
            n, off = 0, 0
            while off < len(data):
                hl = struct.unpack(">I", data[off:off + 4])[0]
                off += 4 + hl
                wl = struct.unpack(">I", data[off:off + 4])[0]
                off += 4 + wl
                n += 1
            return n

        path = self._reader_epub(name="_test_writethrough.epub")
        stub = _Stub()
        eng = reader.ENGINE
        self.addCleanup(setattr, eng, "_book_ctx", None)
        with self._warm_noop(), \
                mock.patch.object(eng, "disk", reader.TTSChapterCache(tmp)), \
                mock.patch.object(eng, "_tts", stub), \
                mock.patch.object(eng, "state", "ready"), \
                mock.patch.object(eng, "default_voice", "v1"), \
                mock.patch.object(eng, "voices", [{"id": "v1", "label": "v1"}]):
            r = self.client.get("/api/reader/chapter?path=%s&n=1" % path)
            self.assertEqual(r.status_code, 200)
            text = r.get_json()["items"][0]["text"]

            r1 = self.client.post("/api/tts/stream",
                                  json={"text": text, "voice": "v1"})
            self.assertEqual(r1.status_code, 200)
            self.assertGreater(frame_count(r1.get_data()), 0)
            calls = len(stub.calls)
            self.assertGreater(calls, 0)

            files = [os.path.join(d, n)
                     for d, _s, ns in os.walk(tmp) for n in ns
                     if n.endswith((".mp3", ".json"))]
            self.assertEqual(len(files), 2,        # one pair for chapter 1
                             [os.path.basename(f) for f in files])

            # replay: same frames from the bundle, model untouched
            r2 = self.client.post("/api/tts/stream",
                                  json={"text": text, "voice": "v1"})
            self.assertEqual(len(stub.calls), calls)
            self.assertEqual(frame_count(r2.get_data()),
                             frame_count(r1.get_data()))

    def test_tts_voices_reports_engine_state(self):
        from webui import reader
        fake = {
            "state": "ready", "error": None, "load_seconds": 12.3,
            "voices": [{"id": "v1", "label": "Test voice"}], "default": "v1",
        }
        with mock.patch.object(reader.ENGINE, "ensure_warm"), \
                mock.patch.object(reader.ENGINE, "status", return_value=fake):
            r = self.client.get("/api/tts/voices")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(data["state"], "ready")
        self.assertEqual(data["voices"][0]["label"], "Test voice")
