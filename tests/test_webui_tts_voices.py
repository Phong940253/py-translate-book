"""`/api/tts/voices/custom`: upload a clip, list clones, delete one.

The model is faked (`_FakeVieneu`), the store and the wrapper are real, so these
tests cover the HTTP contract and the wiring without paying for ONNX.
"""

import io
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pytb import paths, tts as tts_module
from pytb.tts import voicestore
from pytb.tts.engine import TTSEngine
from webui import app as webui_app

from tests.test_tts_voicestore import _FakeVieneu, wav_bytes

_ID = re.compile(r"^custom-[a-z0-9-]+-[0-9a-f]{8}$")


def _added(engine) -> list:
    return [name for name, _path, _denoise in engine._tts.added]


def _fake_engine(state="ready"):
    """A warm TTSEngine whose model is a dictionary instead of ONNX."""
    engine = TTSEngine()
    engine._tts = _FakeVieneu()
    engine.voices = engine._preset_voice_entries(engine._tts)
    engine.default_voice = "Giọng A"
    engine.state = state
    return engine


class CustomVoiceApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = mock.patch.object(paths, "VOICES_DIR", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engine = _fake_engine()
        self._engine_patch = mock.patch.object(tts_module, "ENGINE", self.engine)
        self._engine_patch.start()
        self.addCleanup(self._engine_patch.stop)
        self.client = webui_app.app.test_client()

    def upload(self, payload=None, name="Minh Anh", field="file"):
        data = {"name": name}
        if payload is not None:
            data[field] = (io.BytesIO(payload), "clip.wav")
        return self.client.post("/api/tts/voices/custom", data=data,
                                content_type="multipart/form-data")

    def test_an_uploaded_clip_becomes_a_listed_voice(self):
        self.assertEqual(self.client.get("/api/tts/voices/custom").get_json()["voices"], [])
        response = self.upload(wav_bytes(5.0))
        self.assertEqual(response.status_code, 201)
        voice = response.get_json()["voice"]
        self.assertRegex(voice["id"], _ID)
        self.assertEqual(voice["label"], "Minh Anh")
        self.assertNotIn("wav", voice, "the response must not leak a path")

        listed = self.client.get("/api/tts/voices/custom").get_json()["voices"]
        self.assertEqual([v["id"] for v in listed], [voice["id"]])
        self.assertEqual(_added(self.engine), [voice["id"]])

    def test_a_missing_file_is_a_client_error(self):
        response = self.upload(None)
        self.assertEqual(response.status_code, 400)
        self.assertIn("file", response.get_json()["error"].lower())

    def test_an_upload_that_is_not_audio_is_refused_with_a_reason(self):
        response = self.upload(b"khong phai am thanh")
        self.assertEqual(response.status_code, 400)
        self.assertIn("audio", response.get_json()["error"].lower())
        self.assertEqual(os.listdir(self.tmp), [])

    def test_an_oversized_file_is_refused_before_it_is_read(self):
        with mock.patch.object(voicestore, "MAX_BYTES", 4096):
            response = self.upload(wav_bytes(5.0) * 4)
        self.assertEqual(response.status_code, 400)
        self.assertIn("MB", response.get_json()["error"])

    def test_cloning_while_the_model_is_still_loading_is_a_503(self):
        self.engine.state = "loading"
        response = self.upload(wav_bytes(5.0))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["state"], "loading")
        self.assertEqual(_added(self.engine), [])

    def test_deleting_a_voice_removes_it_from_the_list(self):
        voice = self.upload(wav_bytes(5.0)).get_json()["voice"]
        response = self.client.delete(f"/api/tts/voices/custom/{voice['id']}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/api/tts/voices/custom").get_json()["voices"], [])
        self.assertEqual(self.engine._tts.removed, [voice["id"]])

    def test_deleting_something_that_is_not_a_voice_is_a_404(self):
        for ghost in ("custom-nobody-00000000", "../../config.yaml"):
            with self.subTest(voice=ghost):
                response = self.client.delete(f"/api/tts/voices/custom/{ghost}")
                self.assertEqual(response.status_code, 404)


class CustomVoiceAccessTests(unittest.TestCase):
    """Cloning is an owner action; a remote reader may only look at the list."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for patcher in (
            mock.patch.object(paths, "USERS_PATH", os.path.join(self.tmp, "users.json")),
            mock.patch.object(paths, "VOICES_DIR", os.path.join(self.tmp, "voices")),
            mock.patch.dict(os.environ, {"PYTB_ALLOW_REMOTE": "1"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        from webui import rate_limit
        rate_limit.reset()
        self.addCleanup(rate_limit.reset)
        self.engine = _fake_engine()
        self._engine_patch = mock.patch.object(tts_module, "ENGINE", self.engine)
        self._engine_patch.start()
        self.addCleanup(self._engine_patch.stop)
        self.app = webui_app.create_app()
        self.client = self.app.test_client()

    def request(self, method, path, addr="127.0.0.1", **kwargs):
        return self.client.open(path, method=method, environ_base={"REMOTE_ADDR": addr}, **kwargs)

    def test_a_reader_from_the_internet_cannot_clone_or_delete(self):
        created = self.request("POST", "/api/admin/users", json={
            "name": "reader", "password": "mat-khau-du-dai"}).get_json()
        self.assertEqual(created["user"]["role"], "reader")
        login = self.request("POST", "/api/auth/login", addr="203.0.113.9",
                             json={"name": "reader", "password": "mat-khau-du-dai"})
        self.assertEqual(login.status_code, 200)

        upload = self.request(
            "POST", "/api/tts/voices/custom", addr="203.0.113.9",
            data={"name": "Minh Anh", "file": (io.BytesIO(wav_bytes(5.0)), "clip.wav")},
            content_type="multipart/form-data")
        self.assertEqual(upload.status_code, 403)
        self.assertEqual(_added(self.engine), [])

        listed = self.request("GET", "/api/tts/voices/custom", addr="203.0.113.9")
        self.assertEqual(listed.status_code, 200, "a reader may still pick a voice")


if __name__ == "__main__":
    unittest.main()
