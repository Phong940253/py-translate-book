"""Pages, shell and small APIs: the SPA, caching headers, i18n, PWA."""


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


class PagesTests(WebUITestCase):
    def test_a_dead_running_job_can_be_deleted(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "error"
        self.registry.save(job)
        job.status = "running"          # stale in-memory copy

        with mock.patch("pytb.runner.job_is_alive", return_value=False):
            r = self.client.delete(f"/api/jobs/{job.id}")

        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertIsNone(self.registry.get(job.id))

    def test_a_dead_running_job_can_be_resumed(self):
        """Reported: "cannot resume a running job c803063f".

        The subprocess worker had written "error" to the job JSON while this
        process's cached Job still said "running", so Resume answered 409 for a
        job the UI already showed as errored.
        """
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "error"
        job.error = "WebAI request timed out after 240s"
        self.registry.save(job)
        # Stale in-memory copy, exactly as the parent process keeps it.
        job.status = "running"
        job.error = None

        with mock.patch("pytb.runner.job_is_alive", return_value=False),              mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(started.call_count, 1)
        self.assertEqual(self.registry.get(job.id).status, "running")
        self.assertIsNone(self.registry.get(job.id).error)

    def test_a_job_carries_its_pre_cache_window(self):
        """New/edit job input: the chapters the TTS pre-render may cache."""
        with mock.patch("pytb.runner.start_job"):
            r = self.client.post("/api/jobs", json={
                "engine": "openai",
                "input": self.src,
                "output": self.out,
                "tts_disk_cache": True,
                "tts_precache_from": "5",
                "tts_precache_to": 9,
            })
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        job_id = r.get_json()["job"]["id"]
        params = r.get_json()["job"]["params"]
        self.assertEqual(params["tts_precache_from"], 5)
        self.assertEqual(params["tts_precache_to"], 9)

        job = self.registry.get(job_id)
        job.status = "stopped"
        self.registry.save(job)

        # The editor can move the window, and blanks mean "the whole book".
        r = self.client.patch(f"/api/jobs/{job_id}",
                              json={"tts_precache_from": 7, "tts_precache_to": ""})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        params = r.get_json()["job"]["params"]
        self.assertEqual(params["tts_precache_from"], 7)
        self.assertIsNone(params["tts_precache_to"])

        # An inverted window is refused instead of rendered as nothing.
        r = self.client.patch(f"/api/jobs/{job_id}",
                              json={"tts_precache_from": 9, "tts_precache_to": 3})
        self.assertEqual(r.status_code, 400)
        self.assertIn("tts_precache_to", r.get_json()["error"])

        with mock.patch("pytb.runner.start_job"):
            r = self.client.post("/api/jobs", json={
                "engine": "openai", "input": self.src, "output": self.out,
                "tts_precache_from": 4, "tts_precache_to": 2,
            })
        self.assertEqual(r.status_code, 400)
        self.assertIn("tts_precache_to", r.get_json()["error"])

    def test_a_job_created_with_segment_caps_can_be_edited(self):
        """Saving an edit used to fail with "unsupported job properties:
        segment_max_chars, segment_max_segments" — the caps are set when the
        job is created, so a job that carries them could never be saved."""
        job = self.registry.create({
            "engine": "openai",
            "input": self.src,
            "output": self.out,
            "segment_max_chars": 500,
            "segment_max_segments": 1,
        })
        job.status = "stopped"
        self.registry.save(job)

        r = self.client.patch(
            f"/api/jobs/{job.id}",
            json={"description": "edited", "segment_max_chars": 800,
                  "segment_max_segments": "2"},
        )
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        params = r.get_json()["job"]["params"]
        self.assertEqual(params["description"], "edited")
        self.assertEqual(params["segment_max_chars"], 800)
        self.assertEqual(params["segment_max_segments"], 2)

        # blank / 0 / junk falls back to the config default, as at creation
        r = self.client.patch(
            f"/api/jobs/{job.id}",
            json={"segment_max_chars": "", "segment_max_segments": 0},
        )
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        params = r.get_json()["job"]["params"]
        self.assertIsNone(params["segment_max_chars"])
        self.assertIsNone(params["segment_max_segments"])

    def test_a_live_job_cannot_be_resumed(self):
        """A worker of this process that is still alive must still be refused."""
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        self.registry.save(job)

        with mock.patch("pytb.runner.job_is_alive", return_value=True),              mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 409)
        self.assertEqual(started.call_count, 0)

    def test_a_recently_active_running_record_is_not_taken_over(self):
        """A slow API call is not a dead worker: silence must exceed the
        threshold before a "running" record is relabelled."""
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        self.registry.save(job)                # fresh mtime right now

        with mock.patch("pytb.runner.job_is_alive", return_value=False),                 mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 409)
        self.assertEqual(started.call_count, 0)

    def test_a_running_record_with_a_live_worker_pid_is_refused(self):
        """The PID in the record may belong to another server process, so the
        OS check wins over the local worker map: never start a second run."""
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        job.worker_pid = os.getpid()          # this process is alive
        self.registry.save(job)

        with mock.patch("pytb.runner.job_is_alive", return_value=False),                 mock.patch("webui.app.JOB_STALE_SECS", 0),                 mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 409)
        self.assertEqual(started.call_count, 0)
        body = r.get_json()
        self.assertIn("cannot resume a running job", body["error"])
        # The refusal carries the live state so a stale page can refresh.
        self.assertEqual(body["job"]["status"], "running")

    def test_a_running_record_with_no_worker_is_taken_over(self):
        """Reported: "cannot resume a running job c803063f".

        The record is written by the worker, so a server that watched it die
        (or a second server sharing webui/jobs) reads "running" with nothing
        behind it. A record that has been silent for JOB_STALE_SECS and has no
        live PID belongs to no run: Resume takes it over.
        """
        import time as _time

        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        job.worker_pid = None
        self.registry.save(job)
        # Silence: both the record and its log are older than the threshold.
        stale = _time.time() - 3600
        for name in (f"{job.id}.json", f"{job.id}.log"):
            path = os.path.join(self.registry.job_dir, name)
            with open(path, "a", encoding="utf-8"):
                pass
            os.utime(path, (stale, stale))

        with mock.patch("pytb.runner.job_is_alive", return_value=False),                 mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(started.call_count, 1)
        self.assertEqual(self.registry.get(job.id).status, "running")

    def test_an_unknown_job_property_is_still_rejected(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "stopped"
        self.registry.save(job)
        r = self.client.patch(f"/api/jobs/{job.id}",
                              json={"not_a_job_property": 1})
        self.assertEqual(r.status_code, 400)
        self.assertIn("unsupported job properties", r.get_json()["error"])
        # and the job is untouched
        self.assertNotIn("not_a_job_property",
                         self.registry.get(job.id).params)

    def test_chapter_ready_uses_checkpoint_and_text(self):
        """A finished chapter counts as ready even when its text still trips
        the CJK heuristic, and a late chapter is judged on its own (no
        contiguity: chapter 4 is ready while 2-3 are not)."""
        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_ready_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "book.epub")

        class _Doc(reader.BookDoc):
            def __init__(self):
                self.path = path
                self.chapters = [{"n": i + 1} for i in range(5)]

            def chapter_is_translated(self, n):
                return n == 4          # only a later chapter has a translation

        doc = _Doc()
        self.assertIsNone(reader.checkpoint_info(path))
        self.assertEqual([doc.chapter_ready(n) for n in range(1, 6)],
                         [False, False, False, True, False])

        with open(f"{path}.checkpoint.json", "w", encoding="utf-8") as f:
            f.write('{"last_completed_chapter": 3, "to_chapter": 3}')
        self.assertEqual(reader.checkpoint_info(path)["last_completed"], 3)
        self.assertEqual([doc.chapter_ready(n) for n in range(1, 6)],
                         [True, True, True, True, False])

        with open(f"{path}.checkpoint.json", "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertIsNone(reader.checkpoint_info(path))
        self.assertEqual(doc.chapter_ready(1), False)

    def test_chapter_translation_detection(self):
        from webui import reader

        self.assertTrue(reader.looks_untranslated("下车前调戏了一下黄柏涵。"))
        self.assertFalse(reader.looks_untranslated(
            "Trước khi xuống xe đùa giỡn Huỳnh Bách Hàm."))
        self.assertFalse(reader.looks_untranslated(""))
        self.assertFalse(reader.looks_untranslated(None))
        # a Vietnamese page keeps a few CJK characters — still translated
        self.assertFalse(reader.looks_untranslated(
            "Anh ấy viết chữ 你好 lên bảng rồi cười."))

    def test_html_and_api_pages_are_never_cached(self):
        """F5 (soft reload) must always re-read data from the server, so the
        app shell and every JSON API response carry Cache-Control: no-store."""
        shell = self.client.get("/")
        if shell.status_code == 503:
            self.skipTest("frontend not built (cd frontend && npm run build)")
        self.assertEqual(shell.status_code, 200)
        self.assertIn(shell.headers.get("Cache-Control"), ("no-cache", "no-store"))

        for path in ("/api/jobs", "/api/library", "/health"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertEqual(
                r.headers.get("Cache-Control"),
                "no-store",
                f"{path} must be marked no-store",
            )

    def test_i18n_locales_have_identical_keys(self):
        from webui import i18n as i18n_mod

        vi = set(i18n_mod.TRANSLATIONS["vi"])
        en = set(i18n_mod.TRANSLATIONS["en"])
        self.assertEqual(vi, en)
        # the keys the reader template/js rely on must exist
        for key in ("read.mode_scroll", "read.mode_page", "read.fullscreen",
                    "read.footnote", "read.page_of", "read.eta",
                    "read.time_hm", "read.landmarks", "read.override_font"):
            self.assertIn(key, vi)

    def test_public_clients_are_403_and_tls_probes_stay_quiet(self):
        # The log showed an AWS scanner (18.116.101.220) reaching the port: a
        # TLS handshake answered with 400 "Bad request version" plus a line of
        # raw bytes. The UI holds provider keys (config.yaml), so (a) non-LAN
        # clients never get an answer at all, and (b) non-HTTP request lines
        # never reach the console log.
        r = self.client.get("/health",
                            environ_base={"REMOTE_ADDR": "18.116.101.220"})
        self.assertEqual(r.status_code, 403)
        r = self.client.get("/health", environ_base={"REMOTE_ADDR": "192.168.1.2"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get("/health").status_code, 200)  # loopback

        # opt-out for a tunnel/VPN of the user's own
        os.environ["WEBUI_PUBLIC"] = "1"
        try:
            r = self.client.get("/health",
                                environ_base={"REMOTE_ADDR": "18.116.101.220"})
            self.assertEqual(r.status_code, 200)
        finally:
            os.environ.pop("WEBUI_PUBLIC", None)

        from webui.app import _ProbeQuietHandler

        h = object.__new__(_ProbeQuietHandler)
        h.client_address = ("18.116.101.220", 44321)
        h.address_string = lambda: "18.116.101.220"
        # a TLS ClientHello is not an HTTP request line -> logged nowhere
        h.requestline = "\x16\x03\x01\x00\xee\x01\x00\x00\xea\x03\x03ab"
        with self.assertNoLogs("werkzeug", level="INFO"):
            h.log("info", '"%s" %s %s', h.requestline, 400, "-")
            h.log("error", "code %s, message %s", 400,
                  "Bad request version ('À\\x14À')")
        # real requests keep their access log
        h.requestline = "GET /health HTTP/1.1"
        with self.assertLogs("werkzeug", level="INFO") as lm:
            h.log("info", '"%s" %s %s', "GET /health HTTP/1.1", 200, "15")
        self.assertIn("GET /health", lm.output[0])

    def test_pwa_manifest_and_service_worker(self):
        """The manifest and the worker are served from the built app."""
        if not os.path.isfile(os.path.join(webui_app.DIST, "index.html")):
            self.skipTest("frontend not built (cd frontend && npm run build)")
        m = self.client.get("/manifest.webmanifest")
        self.assertEqual(m.status_code, 200)
        self.assertIn("manifest+json", m.headers.get("Content-Type", ""))
        data = json.loads(m.data)
        self.assertEqual(data["scope"], "/")
        self.assertTrue(data["icons"])
        for icon in data["icons"]:
            r = self.client.get(icon["src"])
            self.assertEqual(r.status_code, 200, icon["src"])
        sw = self.client.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertIn("self.addEventListener", sw.data.decode("utf-8"))
        # the worker must not be cached for long: a new build has to reach
        # installed clients on the next load
        self.assertIn("no-cache", sw.headers.get("Cache-Control", ""))
        # the old /v2 URLs still resolve, one redirect away
        moved = self.client.get("/v2/library")
        self.assertEqual(moved.status_code, 302)
        self.assertTrue(moved.headers["Location"].endswith("/library"))

    def test_set_lang_sets_cookie(self):
        r = self.client.get("/set-lang/en?next=/books")
        self.assertEqual(r.status_code, 302)
        self.assertIn("lang=en", r.headers.get("Set-Cookie", ""))
        # Unsupported language is rejected.
        r2 = self.client.get("/set-lang/xx")
        self.assertEqual(r2.status_code, 400)

    def test_v2_delete_job(self):
        job = self.registry.create(
            {"engine": "openai", "input": "/tmp/in.epub", "output": "/tmp/out.epub"}
        )
        job.status = "error"
        self.registry.save(job)
        r = self.client.delete(f"/api/jobs/{job.id}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["deleted"], job.id)
        self.assertIsNone(self.registry.get(job.id))
