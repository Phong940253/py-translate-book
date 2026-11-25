"""Synthesis, streaming and the pieces the reader hears."""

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




def _tone_take(secs, tail=0.40, sr=48000):
    """Fake model output: ``secs`` of speech followed by ``tail`` of silence.

    Real takes end on a silence tail; a clipped one stops while the talker is
    still mid syllable, which is exactly what ``_ends_abruptly`` looks for.
    """
    total = int(sr * secs)
    quiet = min(total, int(sr * tail))
    return [0.4] * (total - quiet) + [0.0] * quiet


class TtsStreamTests(WebUITestCase):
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

    def test_tts_503_when_engine_not_ready(self):
        from webui import reader
        with mock.patch.object(reader.ENGINE, "ensure_warm"), \
                mock.patch.object(reader.ENGINE, "synthesize",
                                  side_effect=RuntimeError("tts not ready (state=idle)")):
            r = self.client.post("/api/tts", json={"text": "Xin chào"})
        self.assertEqual(r.status_code, 503)
        self.assertIn("not ready", r.get_json()["error"])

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

    def test_a_cold_engine_is_waited_for_instead_of_refused(self):
        """The first press after a server restart used to answer 503 while the
        model was seconds away — on a phone that is a button that does nothing."""
        from webui import reader

        class _Warming:
            def __init__(self):
                self.state = "loading"
                self.waited = 0

            def ensure_warm(self):
                self.state = "loading"

            def wait_until_ready(self, timeout=25.0):
                self.waited += 1
                self.state = "ready"
                return self.state

            def synthesize_stream(self, text, voice=None):
                yield {"i": 0, "s": 0, "e": len(text), "d": 0.4, "sr": 48000,
                       "final": True}, b"RIFFcccc"

        stub = _Warming()
        from webui.api import reader as api_reader

        with mock.patch.object(api_reader.tts, "ENGINE", stub):
            r = self.client.post("/api/tts/stream", json={"text": "Xin chào"})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(stub.waited, 1, "the route did not wait for the warm-up")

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

    def test_a_number_does_not_look_like_a_repeated_phrase(self):
        """Chapter 116 of 都重生了谁谈恋爱啊 lost "mãi mãi".

        The piece reads "Mong 208 sẽ tồn tại mãi mãi," — ten syllables, of which
        the three characters "208" are four ("hai trăm lẻ tám"). Counting them
        as three characters made a normal 2,6 s render look like a model repeat,
        and the retry cap (built from *words*, so "208" contributed none) cut the
        tail off: the reader heard "sẽ tồn tại, mong…".
        """
        from webui import reader

        piece = "“Mong 208 sẽ tồn tại mãi mãi,"
        self.assertEqual(reader._spoken_units(piece), 10)
        self.assertFalse(reader._suspects_extra_copy(piece, 2.60))
        # a real doubled read is still caught
        self.assertTrue(reader._suspects_extra_copy(piece, 3.90))
        # ten syllables is too long for the short-clause cap, so no truncation
        self.assertIsNone(reader._retry_frame_cap(piece))

    def test_the_number_piece_is_not_retried_with_a_truncating_cap(self):
        """The retry that ate "mãi mãi", reproduced with the measured seconds.

        Under the old guard the piece was "suspect" at its true 2,6 s and the
        retry went out with a 21-frame cap, which lands at ~1,4 s: the audio
        stopped after "tồn tại". With the number counted as speech the piece is
        not suspect at all — one honest render, nothing to cut.
        """
        from webui import reader

        piece = "“Mong 208 sẽ tồn tại mãi mãi,"

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                secs = 2.60 if max_new_frames is None else 1.40
                return [0.0] * int(48000 * secs)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize(piece, voice="Hải Đăng")
        self.assertEqual(stub.calls, [None])          # no capped retry at all
        self.assertEqual(wav, reader._to_wav([[0.0] * int(48000 * 2.60)], 48000))

    def test_a_take_that_stops_mid_sentence_is_rendered_again(self):
        """Chapter 151 of 都重生了谁谈恋爱啊 lost "chưa?".

        The piece reads "“Bóng đèn ở 208 sửa xong chưa?”" (ten syllables). The
        model stopped after the number and returned 0,56 s — far too short for
        the text, but never *too long*, so the repeat guard ignored it and the
        clipped take was cached: the reader heard "… hai trăm lẻ tám sửa xong".
        """
        from webui import reader

        piece = "“Bóng đèn ở 208 sửa xong chưa?”"
        self.assertEqual(reader._spoken_units(piece), 10)
        self.assertTrue(reader._suspiciously_short(piece, 0.56))
        self.assertFalse(reader._suspiciously_short(piece, 2.70))

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                secs = 0.56 if len(self.calls) == 1 else 2.70
                return [0.0] * int(48000 * secs)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize(piece, voice="Hải Đăng")
        self.assertEqual(stub.calls, [None, None])   # one plain re-render
        self.assertEqual(wav, reader._to_wav([[0.0] * int(48000 * 2.70)], 48000))

    def test_a_take_clipped_without_being_short_is_rendered_again(self):
        """The ch151 take that was actually cached: 1,68 s for ten syllables.

        Ten syllables in 1,68 s is *fast*, not impossible, so the rate floor
        stays quiet — this take went into the disk bundle and the reader heard
        "… hai trăm lẻ tám sửa xong" without the question. What gives it away is
        the ending: whole readings fade into 0,23–0,50 s of silence (measured
        over the chapter's 91 pieces), while this one ends as loud as its
        middle, i.e. the talker was cut off mid syllable.
        """
        from webui import reader

        piece = "“Bóng đèn ở 208 sửa xong chưa?”"
        clipped = _tone_take(1.68, tail=0.002)
        whole = _tone_take(2.48, tail=0.40)
        # the rate floor cannot see this one, the tail can
        self.assertFalse(reader._suspiciously_short(piece, 1.68))
        self.assertTrue(reader._ends_abruptly(clipped, 48000))
        self.assertFalse(reader._ends_abruptly(whole, 48000))

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                return clipped if len(self.calls) == 1 else whole

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize(piece, voice="Hải Đăng")
        self.assertEqual(stub.calls, [None, None])   # one plain re-render
        self.assertEqual(wav, reader._to_wav([whole], 48000))

    def test_a_clipped_retry_is_retried_again(self):
        """One retry is not enough: the second take is often clipped too.

        Measured on 都重生了谁谈恋爱啊 after the single-retry rule shipped: ~1 cut
        piece per chapter still ended up in the bundle, because the retry came
        back clipped and the old code kept the *first* clipped take.
        """
        from webui import reader

        piece = "“Giang Cần tới phòng 208,”"
        takes = [_tone_take(1.20, tail=0.002),   # clipped, mid number
                 _tone_take(1.70, tail=0.002),   # clipped again
                 _tone_take(2.20, tail=0.40)]    # whole

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                return takes[min(len(self.calls), len(takes)) - 1]

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize(piece, voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 3, "the clipped retry is rendered again")
        self.assertEqual(wav, reader._to_wav([takes[2]], 48000))

    def test_when_every_retry_is_clipped_the_longest_take_wins(self):
        """More of the sentence beats less of it: never cache the short cut."""
        from webui import reader

        piece = "“Ngày 17 tháng 6,”"
        takes = [_tone_take(0.80, tail=0.002), _tone_take(1.60, tail=0.002)]

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                return takes[min(len(self.calls), len(takes)) - 1]

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize(piece, voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 3)          # two retries, then stop
        self.assertEqual(wav, reader._to_wav([takes[1]], 48000))

    def test_a_clipped_take_never_gets_shorter(self):
        """A retry that comes back shorter is not an improvement."""
        from webui import reader

        piece = "“Giang Cần tới phòng 208,”"
        takes = [_tone_take(2.00, tail=0.002), _tone_take(1.10, tail=0.002)]

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                return takes[min(len(self.calls), len(takes)) - 1]

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize(piece, voice="Hải Đăng")
        self.assertEqual(wav, reader._to_wav([takes[0]], 48000))

    def test_ends_abruptly_needs_a_finished_silence_tail(self):
        from webui import reader

        self.assertFalse(reader._ends_abruptly(_tone_take(1.3, tail=0.40), 48000))
        self.assertTrue(reader._ends_abruptly(_tone_take(1.3, tail=0.002), 48000))
        # silence-only pieces (unreadable text, stubs) are never "clipped"
        self.assertFalse(reader._ends_abruptly([0.0] * 48000, 48000))
        self.assertFalse(reader._ends_abruptly([], 48000))
        self.assertFalse(reader._ends_abruptly(_tone_take(1.3, tail=0.40), 0))

    def test_a_repeat_retry_that_comes_back_clipped_is_refused(self):
        """A repeated take beats a missing one: never swap in clipped audio."""
        from webui import reader

        piece = "“Bóng đèn ở 208 sửa xong chưa?”"

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                # first take repeats the phrase (too long), retry stops early
                secs = 3.90 if len(self.calls) == 1 else 0.70
                return [0.0] * int(48000 * secs)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize(piece, voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 2)
        self.assertEqual(wav, reader._to_wav([[0.0] * int(48000 * 3.90)], 48000))

    def test_a_number_heavy_line_is_not_mistaken_for_a_clipped_take(self):
        """"Năm 2007," really is 0,80 s — a re-render would be wasted work."""
        from webui import reader

        self.assertFalse(reader._suspiciously_short("Năm 2007,", 0.80))
        self.assertFalse(reader._suspiciously_short("Đi thôi.", 0.85))
        self.assertFalse(reader._suspiciously_short("Chương 116:", 0.80))

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                return [0.0] * int(48000 * 0.80)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        eng.synthesize("Năm 2007,", voice="Hải Đăng")
        self.assertEqual(stub.calls, [None])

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
