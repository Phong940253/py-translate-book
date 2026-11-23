"""The disk cache: bundles, the manifest, pruning and the endpoints."""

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
    _fake_take,
)




class TtsCacheTests(WebUITestCase):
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

        # bulk delete by range: after a run of chapters was translated again
        varargs = {"from": 3, "to": 6, "chapters": 4, "bytes": 4096,
                   "voice": "v1", "job": None,
                   "disk": {"files": 2, "bytes": 1024}}
        with mock.patch.object(reader.ENGINE, "delete_cached_chapters",
                               return_value=dict(varargs)) as bulk:
            r = self.client.post("/api/tts/cache/delete-range",
                                 json={"path": path, "from": 3, "to": 6,
                                       "voice": "v1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["chapters"], 4)
        self.assertEqual(bulk.call_args.args[1:], (3, 6, "v1"))

        with mock.patch.object(reader.ENGINE, "delete_cached_chapters",
                               side_effect=ValueError("chapter range out of bounds")):
            r = self.client.post("/api/tts/cache/delete-range",
                                 json={"path": path, "from": 3, "to": 9999})
        self.assertEqual(r.status_code, 400)
        self.assertIn("out of bounds", r.get_json()["error"])

        r = self.client.post("/api/tts/cache/delete-range",
                             json={"path": path, "from": "x", "to": 2})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/tts/cache/delete-range",
                             json={"path": path, "from": 1, "to": 2,
                                   "voice": 5})
        self.assertEqual(r.status_code, 400)

        # the old budget endpoint is gone — the cache is uncapped on purpose
        r = self.client.post("/api/tts/cache/limit",
                             json={"max_bytes": 1024})
        self.assertEqual(r.status_code, 404)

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

        eng, _stub, _tmp = self._disk_engine()
        eng.note_chapter("book.epub", 1)
        text = "Một câu đủ dài để kiểm tra nén."
        eng.synthesize(text, voice="v1")
        path = eng.disk._base("v1", "book.epub", 1) + ".mp3"
        self.assertTrue(os.path.isfile(path))
        # float32 samples cost 4 B each in RAM; the on-disk copy is a small
        # fraction of that (MP3, not PCM/WAV).
        takes = [_fake_take(p) for p in reader.split_for_tts(text)]
        raw = 4 * sum(len(t) for t in takes)
        self.assertLess(os.path.getsize(path), raw * 0.5)
        samples, sr = sf.read(path, dtype="float32")
        self.assertEqual(sr, 48000)
        self.assertAlmostEqual(len(samples) / 48000,
                               sum(len(t) for t in takes) / 48000, delta=0.1)
        got = eng.disk.get_item("v1", reader._collapse(text),
                                len(reader.split_for_tts(text)))
        self.assertIsNotNone(got)                          # decodes for playback
        self.assertTrue(all(len(chunk) > 0 for chunk in got))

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

    def test_tts_disk_cache_prunes_legacy_wav_pieces(self):
        eng, _stub, tmp = self._disk_engine()
        legacy = os.path.join(tmp, "ab", "deadbeef.wav")
        os.makedirs(os.path.dirname(legacy), exist_ok=True)
        with open(legacy, "wb") as f:
            f.write(b"RIFF-old-format")
        st = eng.disk.stats()
        self.assertEqual((st["files"], st["bytes"]), (0, 0))
        self.assertFalse(os.path.exists(legacy))

    def test_tts_disk_cache_off_without_a_dir(self):
        from webui import reader

        eng = reader.TTSEngine()
        self.assertIsNone(eng.disk)

        class _Stub:
            sample_rate = 48000

            def infer(self, text, voice=None):
                return _fake_take(text)

        eng._tts = _Stub()
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]
        wav, _ = eng.synthesize("Xin chào.")
        self.assertTrue(wav.startswith(b"RIFF"))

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
