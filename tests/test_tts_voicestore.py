"""Cloned voices: the clip we keep, the id that keys the cache, and the wiring.

No model here: enrolment is a callback, so every rule (id, replacement, limits,
path safety) is checked without ONNX. ``_FakeVieneu`` stands in for the engine.
"""

import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import numpy as np
import soundfile as sf

from pytb import paths
from pytb.tts import voicestore
from pytb.tts.engine import TTSEngine

_ID = re.compile(r"^custom-[a-z0-9-]+-[0-9a-f]{8}$")


def wav_bytes(seconds=6.0, sr=16000, tone=220.0) -> bytes:
    """A short spoken-ish clip: a tone, mono, PCM 16 — enough for soundfile."""
    timeline = np.arange(int(seconds * sr)) / float(sr)
    data = (0.2 * np.sin(2 * np.pi * tone * timeline)).astype(np.float32)
    buffer = io.BytesIO()
    sf.write(buffer, data, sr, format="WAV", subtype="PCM_16")
    return buffer.getvalue()


class _FakeVieneu:
    """The parts of a VieNeu engine the store and the wrapper touch."""

    def __init__(self, fail=()):
        self.sample_rate = 48000
        self._preset_voices = {"Giọng A": {"gender": "Nữ"}}
        self._default_voice = "Giọng A"
        self.added = []
        self.removed = []
        self.fail = set(fail)

    def list_preset_voices(self):
        return [("⭐ Giọng A — Nữ", "Giọng A")]

    def add_voice(self, name, path, denoise=False, description=""):
        if name in self.fail:
            raise RuntimeError("model refused this clip")
        self.added.append((name, path, denoise))
        self._preset_voices[name] = {"gender": "", "description": description}
        return name

    def remove_voice(self, name):
        self.removed.append(name)
        self._preset_voices.pop(name, None)


class VoiceStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = mock.patch.object(paths, "VOICES_DIR", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_clip_becomes_a_voice_with_a_digest_id(self):
        enrolled = []
        item = voicestore.add_voice(
            "Minh Anh", wav_bytes(6.0), lambda vid, path: enrolled.append((vid, path)))
        self.assertRegex(item["id"], _ID)
        self.assertTrue(item["id"].startswith("custom-minh-anh-"))
        self.assertEqual(item["label"], "Minh Anh")
        self.assertAlmostEqual(item["seconds"], 6.0, places=1)
        self.assertEqual(len(enrolled), 1)
        self.assertTrue(os.path.isfile(enrolled[0][1]))
        self.assertTrue(voicestore.voice_path(item["id"]).startswith(self.tmp))
        self.assertEqual([v["id"] for v in voicestore.list_voices()], [item["id"]])

    def test_the_same_clip_twice_does_not_create_a_second_voice(self):
        first = voicestore.add_voice("Minh Anh", wav_bytes(6.0), lambda *a: None)
        second = voicestore.add_voice("Minh Anh", wav_bytes(6.0), lambda *a: None)
        self.assertEqual(first["id"], second["id"], "same clip must keep one id")
        self.assertEqual(len(voicestore.list_voices()), 1)

    def test_a_new_clip_for_the_same_name_replaces_the_old_voice(self):
        """Cached audio is keyed by id: a new reference has to mean a new id,
        or the old voice's rendered paragraphs would be played back."""
        unenrolled = []
        old = voicestore.add_voice("Minh Anh", wav_bytes(6.0, tone=220.0), lambda *a: None,
                                   unenroll=unenrolled.append)
        new = voicestore.add_voice("Minh Anh", wav_bytes(6.0, tone=330.0), lambda *a: None,
                                   unenroll=unenrolled.append)
        self.assertNotEqual(old["id"], new["id"])
        self.assertEqual([v["id"] for v in voicestore.list_voices()], [new["id"]])
        self.assertEqual(unenrolled, [old["id"]])
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, old["id"])),
                         "the replaced clip is still on disk")
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, new["id"])))

    def test_a_short_silent_or_non_audio_upload_is_refused(self):
        cases = {
            "quá ngắn": wav_bytes(1.0),
            "im lặng": self._silence(),
            "rỗng": b"",
            "không phải audio": b"day la mot file van ban, khong phai am thanh",
        }
        for expectation, payload in cases.items():
            with self.subTest(case=expectation):
                with self.assertRaises(voicestore.VoiceError):
                    voicestore.add_voice("Minh Anh", payload, lambda *a: None)
        self.assertEqual(voicestore.list_voices(), [])

    def _silence(self) -> bytes:
        buffer = io.BytesIO()
        sf.write(buffer, np.zeros(16000 * 5, dtype=np.float32), 16000,
                 format="WAV", subtype="PCM_16")
        return buffer.getvalue()

    def test_a_long_clip_is_cut_to_the_stored_limit(self):
        item = voicestore.add_voice("Minh Anh", wav_bytes(45.0), lambda *a: None)
        self.assertAlmostEqual(item["seconds"], voicestore.MAX_SECONDS, places=1)

    def test_the_label_cannot_choose_a_path(self):
        item = voicestore.add_voice("../../etc/passwd", wav_bytes(5.0), lambda *a: None)
        self.assertRegex(item["id"], _ID)
        self.assertNotIn("..", item["id"])
        self.assertEqual(os.path.dirname(voicestore.voice_path(item["id"])),
                         os.path.join(os.path.realpath(self.tmp), item["id"]))

    def test_a_voice_the_model_rejects_is_not_kept(self):
        def refuse(*_args):
            raise RuntimeError("model refused this clip")

        with self.assertRaises(voicestore.VoiceError):
            voicestore.add_voice("Minh Anh", wav_bytes(5.0), refuse)
        self.assertEqual(voicestore.list_voices(), [])
        self.assertEqual(os.listdir(self.tmp), [], "a refused clip left files behind")

    def test_remove_deletes_the_clip_and_forgets_the_voice(self):
        unenrolled = []
        item = voicestore.add_voice("Minh Anh", wav_bytes(5.0), lambda *a: None)
        removed = voicestore.remove_voice(item["id"], unenroll=unenrolled.append)
        self.assertEqual(removed["id"], item["id"])
        self.assertEqual(unenrolled, [item["id"]])
        self.assertEqual(voicestore.list_voices(), [])
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, item["id"])))
        with self.assertRaises(voicestore.VoiceError):
            voicestore.remove_voice(item["id"])

    def test_an_unknown_id_is_not_a_path(self):
        with self.assertRaises(voicestore.VoiceError):
            voicestore.voice_path("../../config.yaml")
        with self.assertRaises(voicestore.VoiceError):
            voicestore.voice_path("custom-x-00000000/../../../config.yaml")

    def test_the_manifest_is_written_atomically(self):
        item = voicestore.add_voice("Minh Anh", wav_bytes(5.0), lambda *a: None)
        with open(voicestore.manifest_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(list(data["voices"]), [item["id"]])
        self.assertFalse(os.path.exists(voicestore.manifest_path() + ".part"))


class EngineWiringTests(unittest.TestCase):
    """The wrapper: a new clone is usable at once, on playback and pre-render."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = mock.patch.object(paths, "VOICES_DIR", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engine = TTSEngine()
        self.tts = _FakeVieneu()
        self.engine._tts = self.tts
        self.engine.state = "ready"
        self.engine.voices = self.engine._preset_voice_entries(self.tts)
        self.engine.default_voice = "Giọng A"

    def test_the_new_voice_is_selectable_without_reloading_the_engine(self):
        item = self.engine.add_custom_voice("Minh Anh", wav_bytes(5.0))
        ids = [v["id"] for v in self.engine.status()["voices"]]
        self.assertIn(item["id"], ids)
        # _session falls back to the default for anything it does not know, so
        # this asserts the voice list really was refreshed.
        _tts, _sr, resolved = self.engine._session(item["id"])
        self.assertEqual(resolved, item["id"])
        self.assertEqual(self.tts.added[-1][0], item["id"])
        self.assertFalse(self.tts.added[-1][2], "the stored clip must not be denoised twice")

    def test_a_pre_render_worker_knows_the_cloned_voices(self):
        item = self.engine.add_custom_voice("Minh Anh", wav_bytes(5.0))
        self.engine._synth_factory = lambda: _FakeVieneu()
        slots = self.engine.synth_slots(2, item["id"])
        self.assertEqual(len(slots), 2)
        worker = slots[1].tts
        self.assertIn(item["id"], worker._preset_voices)

    def test_one_broken_clip_does_not_kill_the_others(self):
        good = voicestore.add_voice("Minh Anh", wav_bytes(5.0), lambda *a: None)
        bad = voicestore.add_voice("Hỏng", wav_bytes(5.5, tone=330.0), lambda *a: None)
        fake = _FakeVieneu(fail={bad["id"]})
        entries = self.engine._custom_voice_entries(fake)
        self.assertEqual([e["id"] for e in entries], [good["id"]])

    def test_removing_the_default_clone_falls_back_to_a_preset(self):
        item = self.engine.add_custom_voice("Minh Anh", wav_bytes(5.0))
        self.engine.default_voice = item["id"]
        self.engine.remove_custom_voice(item["id"])
        self.assertEqual(self.engine.default_voice, "Giọng A")
        self.assertNotIn(item["id"], [v["id"] for v in self.engine.voices])

    def test_a_stored_voice_is_enrolled_when_the_engine_loads(self):
        item = voicestore.add_voice("Minh Anh", wav_bytes(5.0), lambda *a: None)
        entries = self.engine._custom_voice_entries(self.tts)
        self.assertEqual([e["id"] for e in entries], [item["id"]])
        self.assertTrue(entries[0]["custom"])
        self.assertEqual(entries[0]["label"], "Minh Anh")


if __name__ == "__main__":
    unittest.main()
