"""Offline audio packs: size, timeline and the two encoders.

The pack is what a phone stores for offline listening, so two things must not
regress: **bytes** (a pack bigger than a quarter of the bundle defeats the
feature) and **timing** (the reader divides the audio position by it to move the
highlight). Both are pinned here against a synthetic bundle built through the
real cache, not against hand-written JSON.

The ffmpeg path and the libsndfile fallback are both exercised — the fallback is
what runs on a machine without ffmpeg and it must still be a pack, not an error.
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pytb.tts import offline
from pytb.tts.cache import TTSChapterCache

SR = 48000
BOOK = "Offline.epub"
VOICE = "v1"


def _tone(seconds: float, freq: float = 220.0) -> np.ndarray:
    """A steady tone: encoders treat real speech the same way at this bitrate."""
    t = np.arange(int(seconds * SR), dtype=np.float32) / SR
    return (0.2 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _make_bundle(root: str, paragraphs=(60.0, 40.0, 50.0)) -> dict:
    """A cached chapter with real paragraph streams, and its ``info`` dict."""
    cache = TTSChapterCache(root)
    texts = ["Đoạn một %d." % i for i in range(len(paragraphs))]
    for index, seconds in enumerate(paragraphs):
        data = _tone(seconds, 200.0 + 40 * index)
        pieces = [(0, 0, int(data.size), int(data.size))]
        cache.put_item(VOICE, BOOK, 1, texts[index],
                       [(p[0], p[1], p[2]) for p in pieces], [data], SR)
    info = cache.chapter_audio(BOOK, VOICE, 1, [(i, t) for i, t in enumerate(texts)])
    cache.close()
    return info


class OfflinePackCase(unittest.TestCase):
    """One real bundle for the whole class; every test gets its own pack store.

    Encoding 150 s of audio per test would cost a minute for numbers that do not
    depend on the test, so the bundle is built once and only the packs (fast)
    are rebuilt.
    """

    @classmethod
    def setUpClass(cls):
        cls.cache_tmp = tempfile.mkdtemp()
        cls.info = _make_bundle(os.path.join(cls.cache_tmp, "tts"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.cache_tmp, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pack_root = os.path.join(self.tmp, "packs")
        self.packs = offline.OfflinePacks(self.pack_root, max_bytes=0)

    def build(self, kbps: int = 24) -> dict:
        doc = self.packs.build(BOOK, VOICE, 1, kbps, self.info)
        self.assertIsNotNone(doc, "the pack builder refused a valid bundle")
        return doc


class TestSize(OfflinePackCase):
    def test_a_pack_is_a_quarter_of_the_bundle_or_less(self):
        doc = self.build()
        source = sum(int(item["len"]) for item in self.info["items"])
        self.assertEqual(doc["codec"], "opus")
        self.assertLessEqual(doc["bytes"], 0.25 * source,
                             "24 kbps Opus must stay under 25 %% of the bundle")

    def test_without_ffmpeg_the_mp3_fallback_is_still_small_and_valid(self):
        with mock.patch.object(offline, "ffmpeg_path", return_value=None):
            doc = self.build()
        source = sum(int(item["len"]) for item in self.info["items"])
        self.assertEqual(doc["codec"], "mp3")
        self.assertLessEqual(doc["bytes"], 0.5 * source)
        self.assertGreater(offline._playable_seconds(
            self.packs.audio_path(BOOK, VOICE, 1, 24)), 0.0)

    def test_a_higher_quality_is_a_bigger_pack(self):
        low = self.packs.build(BOOK, VOICE, 1, 24, self.info)
        high = self.packs.build(BOOK, VOICE, 1, 48, self.info)
        self.assertGreater(high["bytes"], low["bytes"])


class TestTimeline(OfflinePackCase):
    def test_every_paragraph_is_decoded_not_only_the_first_stream(self):
        doc = self.build()
        # Three paragraphs of 60 + 40 + 50 s. Decoding the bundle as one file
        # stops at the first MPEG stream and would report ~60 s.
        self.assertAlmostEqual(doc["total"], 150.0, delta=1.5)
        self.assertEqual(len(doc["items"]), 3)

    def test_starts_increase_and_match_the_durations(self):
        doc = self.build()
        starts = [item["start"] for item in doc["items"]]
        self.assertEqual(starts, sorted(starts))
        self.assertLessEqual(sum(item["dur"] for item in doc["items"]),
                             doc["total"] + 0.01)

    def test_the_timeline_matches_the_file_that_is_served(self):
        doc = self.build()
        played = offline._playable_seconds(self.packs.audio_path(BOOK, VOICE, 1, 24))
        self.assertAlmostEqual(played, doc["total"], delta=0.1)

    def test_sentence_parts_survive_the_transcode(self):
        doc = self.build()
        self.assertTrue(all(item["parts"] for item in doc["items"]))

    def test_a_wild_duration_does_not_move_the_highlight(self):
        timing = [{"i": 0, "dur": 1.0}, {"i": 1, "dur": 1.0}]
        offline._scale_timeline(timing, claimed=2.0, real=40.0)
        self.assertEqual([t["dur"] for t in timing], [1.0, 1.0])

    def test_a_small_drift_is_applied(self):
        timing = [{"i": 0, "dur": 1.0}, {"i": 1, "dur": 1.0}]
        offline._scale_timeline(timing, claimed=2.0, real=2.1)
        self.assertAlmostEqual(timing[1]["start"], 1.05)


class TestInventory(OfflinePackCase):
    def test_meta_is_what_gets_served_not_a_guess(self):
        doc = self.build()
        saved = self.packs.meta(BOOK, VOICE, 1, 24)
        self.assertEqual(saved["bytes"], doc["bytes"])
        self.assertEqual(len(saved["items"]), 3)
        self.assertTrue(saved["exact"])

    def test_a_missing_pack_has_no_meta(self):
        self.assertIsNone(self.packs.meta(BOOK, VOICE, 9, 24))
        self.assertFalse(self.packs.has(BOOK, VOICE, 9, 24))

    def test_the_store_has_no_size_cap_by_default(self):
        # The user keeps their own audio: nothing is evicted unless a limit is
        # asked for. A cap here would silently delete chapters on a long book.
        self.assertEqual(offline._DEFAULT_MAX_BYTES, 0)
        self.assertEqual(offline.packs_for(self.pack_root).max_bytes, 0)
        self.packs.build(BOOK, VOICE, 1, 48, self.info)
        self.assertEqual(self.packs.evict_lru(), 0)
        self.assertTrue(self.packs.has(BOOK, VOICE, 1, 48))

    def test_the_eviction_keeps_the_newest_and_drops_the_rest(self):
        sizes = {}
        for kbps in (24, 32, 48):
            sizes[kbps] = self.packs.build(BOOK, VOICE, 1, kbps, self.info)["bytes"]
        limit = sizes[48] + 10
        # Start empty: an existing pack is a cache hit and a hit never evicts.
        shutil.rmtree(self.pack_root, ignore_errors=True)
        packs = offline.OfflinePacks(self.pack_root, max_bytes=limit)
        for kbps in (24, 32, 48):
            packs.build(BOOK, VOICE, 1, kbps, self.info)
        self.assertLessEqual(packs.total_bytes(), max(limit, sizes[48]))
        self.assertTrue(packs.has(BOOK, VOICE, 1, 48), "the newest pack was evicted")
        self.assertFalse(packs.has(BOOK, VOICE, 1, 24), "the oldest pack survived")

    def test_a_pack_is_built_once(self):
        self.build()
        with mock.patch.object(offline, "_decode_items") as decode:
            again = self.packs.build(BOOK, VOICE, 1, 24, self.info)
        decode.assert_not_called()
        self.assertIsNotNone(again)


if __name__ == "__main__":
    unittest.main()
