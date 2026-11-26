"""The offline-pack endpoints: manifest, on-demand build, Range, background job.

These routes are what the phone calls to fill its own cache, so the contract has
three parts that must hold: the manifest can answer **before** anything is built
(with an estimate), a chapter request **builds on demand** and then serves bytes
that honour ``Range``, and a whole-book request is a background job the client
can poll instead of hanging a download for an hour.

The TTS engine is never warmed: ``ENGINE.chapter_audio`` is replaced with the
timing of a synthetic bundle, which is exactly the input the builder needs.
"""

import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pytb.tts import offline
from pytb.tts.cache import TTSChapterCache

from tests.web_support import WebUITestCase, _FakeBookDoc  # noqa: F401  (fixtures)
from tests.test_tts_offline import _make_bundle


class TtsOfflineRoutes(WebUITestCase):
    def setUp(self):
        super().setUp()
        self.cache_tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.cache_tmp, True)
        self.info = _make_bundle(os.path.join(self.cache_tmp, "tts"))
        self.pack_root = os.path.join(self.tmp, "packs")
        packs = offline.OfflinePacks(self.pack_root, max_bytes=0)
        patcher = mock.patch.object(offline, "PACKS", packs)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.packs = packs
        self.path = self._reader_epub()
        self.engine = mock.patch("pytb.tts.ENGINE.chapter_audio",
                                 new=lambda *_a, **_k: self.info)
        self.engine.start()
        self.addCleanup(self.engine.stop)
        self.book = os.path.basename(self.path)

    def chapter(self, **extra):
        args = "path=%s&n=1&q=24" % self.path
        for key, value in extra.items():
            args += "&%s=%s" % (key, value)
        return "/api/tts/offline/chapter?" + args

    def test_the_manifest_answers_before_anything_is_built(self):
        r = self.client.get("/api/tts/offline/manifest?path=%s&q=24" % self.path)
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(data["q"], 24)
        self.assertGreater(len(data["chapters"]), 0)
        self.assertEqual(data["total"], len(data["chapters"]))
        self.assertEqual(data["ready"], 0)
        entry = data["chapters"][0]
        self.assertFalse(entry["ready"])
        self.assertGreaterEqual(entry["bytes"], 0)

    def test_a_chapter_request_builds_the_pack_and_serves_it(self):
        r = self.client.get(self.chapter())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Content-Type"], "audio/ogg")
        body = r.data
        self.assertGreater(len(body), 1000)
        self.assertEqual(body[:4], b"OggS")
        self.assertEqual(r.headers["Accept-Ranges"], "bytes")
        self.assertTrue(self.packs.has(self.book, "", 1, 24))
        self.assertTrue(self.packs.meta(self.book, "", 1, 24)["exact"])

    def test_a_range_request_gets_exactly_that_slice(self):
        full = self.client.get(self.chapter()).data
        r = self.client.get(self.chapter(), headers={"Range": "bytes=100-199"})
        self.assertEqual(r.status_code, 206)
        self.assertEqual(len(r.data), 100)
        self.assertEqual(r.data, full[100:200])
        self.assertEqual(r.headers["Content-Range"],
                         "bytes 100-199/%d" % len(full))

    def test_meta_is_the_timeline_the_reader_uses(self):
        self.client.get(self.chapter())
        data = self.client.get(self.chapter(meta=1)).get_json()
        self.assertTrue(data["available"])
        self.assertTrue(data["exact"])
        self.assertEqual(len(data["items"]), 3)
        self.assertGreater(data["total"], 100)
        self.assertAlmostEqual(data["items"][0]["start"], 0.0)

    def test_an_uncached_chapter_is_409_not_an_empty_file(self):
        with mock.patch("pytb.tts.ENGINE.chapter_audio",
                        new=lambda *_a, **_k: {"missing": [1]}):
            r = self.client.get(self.chapter())
        self.assertEqual(r.status_code, 409)
        self.assertFalse(r.get_json()["available"])

    def test_a_bad_quality_falls_back_to_24(self):
        self.client.get(self.chapter(q=999))
        self.assertTrue(self.packs.has(self.book, "", 1, offline.QUALITY_DEFAULT))

    def test_the_build_job_reports_progress_until_done(self):
        r = self.client.post("/api/tts/offline/build",
                             json={"path": self.path, "q": 24, "from": 1, "to": 1})
        self.assertEqual(r.status_code, 202)
        deadline = time.time() + 120
        state = {}
        while time.time() < deadline:
            state = self.client.get(
                "/api/tts/offline/status?path=%s&q=24" % self.path).get_json()
            if state["state"] in ("done", "error", "stopped"):
                break
            time.sleep(0.1)
        self.assertEqual(state["state"], "done", state)
        self.assertEqual(state["done"], 1)
        self.assertGreater(state["bytes"], 0)
        self.assertTrue(self.packs.has(self.book, "", 1, 24))

    def test_clearing_a_book_removes_its_packs(self):
        self.client.get(self.chapter())
        r = self.client.post("/api/tts/offline/clear", json={"path": self.path})
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(r.get_json()["files"], 1)
        self.assertFalse(self.packs.has(self.book, "", 1, 24))

    def test_the_pack_list_reports_real_sizes(self):
        self.client.get(self.chapter())
        data = self.client.get("/api/tts/offline/packs?path=%s&q=24"
                               % self.path).get_json()
        self.assertEqual(len(data["chapters"]), 1)
        self.assertEqual(data["chapters"][0]["codec"], "opus")
        self.assertEqual(data["bytes"], self.packs.meta(self.book, "", 1, 24)["bytes"])


if __name__ == "__main__":
    unittest.main()
