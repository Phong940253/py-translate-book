"""Job API: create, run, monitor, stop, resume, delete."""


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
    _SubprocEngine,
    _SubprocSlowEngine,
)


class JobsTests(WebUITestCase):
    def test_create_and_run_job(self):
        job_id = self._post_job({
                "engine": "openai",
                "input": self.src,
                "output": self.out,
                "from_chapter": "1",
                "to_chapter": "1",
                "from_lang": "EN",
                "to_lang": "VI",
        })

        # Wait for the background runner to finish.
        job = None
        for _ in range(100):
            job = self.registry.get(job_id)
            if job and job.status in ("done", "error", "stopped"):
                break
            time.sleep(0.1)

        self.assertIsNotNone(job)
        self.assertEqual(job.status, "done", job.error)
        self.assertTrue(os.path.exists(self.out))

        # Output contains the stubbed translation.
        out_book = epub.read_epub(self.out)
        found = False
        for item in out_book.get_items():
            content = getattr(item, "content", b"")
            text = content.decode("utf-8", "ignore") if isinstance(content, bytes) else content
            if "Xin chào" in text:
                found = True
        self.assertTrue(found)

        # Job view page renders.
        rv = self.client.get(f"/api/jobs/{job_id}")
        self.assertEqual(rv.status_code, 200)

    def test_delete_job_drops_record_but_keeps_the_book(self):
        job = self.registry.create(
            {"engine": "openai", "input": "/tmp/in.epub", "output": "/tmp/out.epub"}
        )
        job.status = "done"
        self.registry.save(job)
        book = os.path.join(self.tmp, "out.epub")
        with open(book, "w", encoding="utf-8") as fh:
            fh.write("epub")

        r = self.client.delete(f"/api/jobs/{job.id}")
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(self.registry.get(job.id))
        self.assertTrue(os.path.exists(book), "deleting a job must not delete the book")

        # a second delete answers 404: the record is gone
        r2 = self.client.delete(f"/api/jobs/{job.id}")
        self.assertEqual(r2.status_code, 404)

    def test_delete_job_refuses_while_running(self):
        job = self.registry.create(
            {"engine": "openai", "input": "/tmp/in.epub", "output": "/tmp/out.epub"}
        )
        job.status = "running"
        self.registry.save(job)
        self.assertEqual(self.client.delete(f"/api/jobs/{job.id}").status_code, 409)
        self.assertIsNotNone(self.registry.get(job.id))

    def test_job_chapters_lists_the_book_with_checkpoint_progress(self):
        """The chapter table answers "which chapter is 232" and "is it done".

        Rows come from the EPUB's own chapter index, while the translated flag
        comes from the checkpoint file -- which outlives the job record, so a
        restarted server does not lose it.
        """
        job_id = self._post_job({
            "engine": "openai",
            "input": self.src,
            "output": self.out,
            "from_chapter": "1",
            "to_chapter": "1",
        })
        with open(f"{self.out}.checkpoint.json", "w", encoding="utf-8") as f:
            json.dump({
                "input": self.src,
                "output": self.out,
                "last_completed_chapter": 1,
                "to_chapter": 2,
                "completed": False,
            }, f)

        rv = self.client.get(f"/api/jobs/{job_id}/chapters")
        self.assertEqual(rv.status_code, 200)
        data = rv.get_json()
        self.assertTrue(data["chapters"], "the test EPUB has one chapter")
        first = data["chapters"][0]
        self.assertEqual(first["n"], 1)
        self.assertTrue(first["translated"])
        self.assertGreater(first["chars"], 0)
        self.assertEqual(data["last_completed"], 1)
        self.assertEqual(data["total"], len(data["chapters"]))
        self.assertIsNone(data["error"])

    def test_job_chapters_survives_a_missing_book(self):
        """A deleted or moved EPUB must not break the job page: 200, no rows."""
        job_id = self._post_job({
            "engine": "openai",
            "input": self.src,
            "output": self.out,
            "from_chapter": "1",
            "to_chapter": "1",
        })
        os.remove(self.src)
        rv = self.client.get(f"/api/jobs/{job_id}/chapters")
        self.assertEqual(rv.status_code, 200)
        data = rv.get_json()
        self.assertEqual(data["chapters"], [])
        self.assertEqual(data["last_completed"], 0)

    def test_job_chapters_unknown_job_is_404(self):
        rv = self.client.get("/api/jobs/nope/chapters")
        self.assertEqual(rv.status_code, 404)
        self.assertEqual(rv.get_json()["error"], "job not found")

    def test_job_detail_offers_the_translation_once_the_file_exists(self):
        """The detail payload points at the output, not the source book.

        A stopped or errored job already holds the chapters it finished; that
        file is what the UI offers to read."""
        out = os.path.join(self.tmp, "out.epub")
        with open(out, "wb") as f:
            f.write(b"PK")            # the file only has to exist
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": out}
        )
        job.status = "error"
        self.registry.save(job)

        payload = self.client.get(f"/api/jobs/{job.id}").get_json()["job"]
        self.assertTrue(payload["output_exists"])
        self.assertEqual(payload["params"]["output"], out)

        os.remove(out)
        payload = self.client.get(f"/api/jobs/{job.id}").get_json()["job"]
        self.assertFalse(payload["output_exists"], "a missing output must not be offered")

    def test_job_is_alive_tracks_thread_workers(self):
        import threading
        import pytb.runner as cr_mod

        cr_mod._THREADS.clear()
        self.addCleanup(cr_mod._THREADS.clear)
        self.assertFalse(cr_mod.job_is_alive("nope"))
        stop = threading.Event()
        t = threading.Thread(target=stop.wait, daemon=True)
        cr_mod._THREADS["t1"] = t
        t.start()
        try:
            self.assertTrue(cr_mod.job_is_alive("t1"))
        finally:
            stop.set()
            t.join(timeout=5)
        self.assertFalse(cr_mod.job_is_alive("t1"))

    def test_job_monitoring_events(self):
        # A finished job must have emitted chunk_progress events and recorded
        # live monitoring data (API timing + current chunk diff) into progress.
        job_id = self._post_job({
                "engine": "openai",
                "input": self.src,
                "output": self.out,
                "from_chapter": "1",
                "to_chapter": "1",
                "from_lang": "EN",
                "to_lang": "VI",
        })

        job = None
        for _ in range(100):
            job = self.registry.get(job_id)
            if job and job.status in ("done", "error", "stopped"):
                break
            time.sleep(0.1)
        self.assertEqual(job.status, "done", job.error)

        events = [e for e in job.events if e[0] == "chunk_progress"]
        self.assertTrue(events, "expected at least one chunk_progress event")
        self.assertEqual(events[-1][1]["index"], events[-1][1]["total"])

        api = job.progress.get("api")
        self.assertIsNotNone(api)
        self.assertGreater(api["calls"], 0)
        self.assertGreaterEqual(api["total_ms"], 0.0)

        cc = job.progress.get("current_chunk")
        self.assertIsNotNone(cc)
        self.assertIn("Hello", cc["source"])
        self.assertIn("Xin chào", cc["translated"])

        # word-level diff must be attached to the current chunk
        diff = cc.get("diff")
        self.assertIsNotNone(diff)
        self.assertIn("lines", diff)
        self.assertIn("added_words", diff)
        self.assertIn("removed_words", diff)
        self.assertGreater(diff["added_words"], 0)

        # structure + koboSpan coverage must be attached too
        struct = cc.get("structure")
        self.assertIsNotNone(struct)
        self.assertIn("same", struct)
        self.assertIn("tag_diff", struct)
        self.assertIn("coverage", struct)
        self.assertIn("missing", struct["coverage"])
        self.assertIn("total_source", struct["coverage"])
        self.assertGreater(struct["source_tags"], 0)
        self.assertIsInstance(struct["same"], bool)

    def test_job_monitoring_failed_chunk(self):
        # A chunk whose model output drops HTML tags must surface on the live
        # monitor with status="failed" (so a dropped koboSpan would be visible),
        # while the job still finishes (give-up returns the original chunk).
        import pytb.job as job_mod
        import pytb.translator as translator_mod

        orig_build = job_mod.build_engine
        job_mod.build_engine = lambda *a, **k: BadStructureEngine()
        self.addCleanup(lambda: setattr(job_mod, "build_engine", orig_build))

        # Keep the retry loop short so the (always-failing) chunk gives up fast.
        orig_default = translator_mod.DEFAULT_MAX_TRIES
        translator_mod.DEFAULT_MAX_TRIES = 2
        self.addCleanup(
            lambda: setattr(translator_mod, "DEFAULT_MAX_TRIES", orig_default)
        )

        # The structural guard lives in the chunk pipeline, so this job runs
        # with segment mode off (in segment mode the model never sees markup,
        # which is why tags cannot be dropped in the first place).
        legacy_config = os.path.join(self.tmp, "legacy-config.yaml")
        with open(legacy_config, "w", encoding="utf-8") as fh:
            fh.write("translation:\n  segment_translation:\n    enabled: false\n")

        job_id = self._post_job({
                "engine": "openai",
                "input": self.src,
                "output": self.out,
                "from_chapter": "1",
                "to_chapter": "1",
                "from_lang": "EN",
                "to_lang": "VI",
                "config_path": legacy_config,
        })

        job = None
        for _ in range(100):
            job = self.registry.get(job_id)
            if job and job.status in ("done", "error", "stopped"):
                break
            time.sleep(0.1)
        self.assertEqual(job.status, "done", job.error)

        # at least one chunk_progress event reported the failed attempt
        failed_events = [
            e
            for e in job.events
            if e[0] == "chunk_progress"
            and (e[1].get("stats") or {}).get("current_chunk", {}).get("status") == "failed"
        ]
        self.assertTrue(failed_events, "expected a chunk_progress with status=failed")
        cc = failed_events[-1][1]["stats"]["current_chunk"]
        self.assertEqual(cc["status"], "failed")
        self.assertIsNotNone(cc.get("error"))
        # the persisted current chunk also reflects the failure
        self.assertEqual(
            (job.progress.get("current_chunk") or {}).get("status"), "failed"
        )

    def test_job_rules_endpoint_scopes_to_a_chapter(self):
        """?chapter=N returns only the characters that chapter's analysis
        named (the full dictionary + every analysis is ~1MB of JSON)."""
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        rules_path = os.path.splitext(self.out)[0] + ".rules.json"
        with open(rules_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "characters": {
                        "Trần Trứ": {
                            "names": ["Trần Trứ"],
                            "calls": {"Hoàng Bách Hàm": "tôi - anh"},
                            "pronouns": {},
                            # quan hệ nằm trong nhân vật (schema gộp)
                            "relations": {
                                "Hoàng Bách Hàm": {
                                    "type": "người yêu",
                                    "label": "người yêu: xưng anh/em",
                                },
                                "Người lạ": "hàng xóm",
                            },
                            "notes": "",
                        },
                        "Hoàng Bách Hàm": {
                            "names": ["Hoàng Bách Hàm"],
                            "calls": {"Trần Trứ": "em - tôi"},
                            "pronouns": {},
                            "notes": "",
                        },
                        "Người lạ": {
                            "names": ["Người lạ"],
                            "calls": {},
                            "pronouns": {},
                            "notes": "",
                        },
                    },
                    "narration_defaults": {"Trần Trứ": "hắn"},
                    "fallback": "tôi - người khác",
                    "_chapter_analyses": {
                        "5": (
                            "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
                            "Trần Trứ -> Hoàng Bách Hàm: tôi - anh"
                        ),
                    },
                },
                fh,
                ensure_ascii=False,
            )

        # Full payload (no chapter) — unchanged behaviour.
        data = self.client.get(f"/api/jobs/{job.id}/rules").get_json()
        self.assertEqual(
            set(data["characters"]),
            {"Trần Trứ", "Hoàng Bách Hàm", "Người lạ"},
        )
        self.assertIsNone(data["meta"]["chapter"])
        self.assertEqual(data["meta"]["total_characters"], 3)
        self.assertIn("5", data["analyses"])
        # relationships travel inside their character, never as a sibling key
        self.assertNotIn("relations", data)
        rels = data["characters"]["Trần Trứ"]["relations"]
        self.assertEqual(rels["Hoàng Bách Hàm"]["type"], "người yêu")
        # a bare string written by hand is normalised on load …
        self.assertEqual(rels["Người lạ"]["type"], "hàng xóm")
        self.assertEqual(rels["Người lạ"]["label"], "hàng xóm")
        # …and marked as a hand edit, so the next analysis cannot overwrite it
        self.assertEqual(rels["Người lạ"]["source"], "user")
        self.assertEqual(data["characters"]["Hoàng Bách Hàm"].get("relations", {}), {})

        # Scoped payload: only chapter 5's characters + only its analysis.
        data = self.client.get(f"/api/jobs/{job.id}/rules?chapter=5").get_json()
        self.assertEqual(set(data["characters"]), {"Trần Trứ", "Hoàng Bách Hàm"})
        self.assertNotIn("Người lạ", data["characters"])
        # a returned character keeps its whole relationship profile
        self.assertIn(
            "Hoàng Bách Hàm", data["characters"]["Trần Trứ"]["relations"]
        )
        self.assertEqual(data["meta"]["chapter"], 5)
        self.assertEqual(data["meta"]["returned_characters"], 2)
        self.assertTrue(data["meta"]["has_analysis"])
        self.assertEqual(set(data["analyses"]), {"5"})
        self.assertEqual(data["fallback"], "tôi - người khác")

        # A chapter never analysed → empty subset, but still a well-formed 200.
        data = self.client.get(f"/api/jobs/{job.id}/rules?chapter=999").get_json()
        self.assertEqual(data["characters"], {})
        self.assertEqual(data["analyses"], {})
        self.assertFalse(data["meta"]["has_analysis"])
        self.assertEqual(data["meta"]["total_characters"], 3)

        # Bad chapter parameter is rejected, not silently ignored.
        r = self.client.get(f"/api/jobs/{job.id}/rules?chapter=abc")
        self.assertEqual(r.status_code, 400)

        # Unknown job stays a 404.
        self.assertEqual(self.client.get("/api/jobs/nope/rules").status_code, 404)

    def test_job_state_endpoint_reads_persisted_progress(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        job.progress = {
            "total_chapters": 10,
            "current_chapter": 3,
            "last_completed": 2,
        }
        self.registry.save(job)

        r = self.client.get(f"/api/jobs/{job.id}/state")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        data = r.get_json()
        self.assertEqual(data["status"], "running")
        self.assertEqual(data["progress"]["current_chapter"], 3)

    def test_job_stream_sends_retry_and_terminal_events(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "done"
        job.progress = {"total_chapters": 2, "last_completed": 2}
        self.registry.save(job)

        r = self.client.get(f"/api/jobs/{job.id}/stream")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/event-stream", r.headers["Content-Type"])
        self.assertEqual(r.headers.get("Cache-Control"), "no-cache")
        body = r.get_data(as_text=True)
        self.assertIn("retry: 2000", body)
        self.assertIn('"type": "progress"', body)
        self.assertIn('"type": "end"', body)
        self.assertIn('"status": "done"', body)

    def test_job_update_returns_persisted_payload_for_stopped_job(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "stopped"
        self.registry.save(job)

        response = self.client.patch(
            f"/api/jobs/{job.id}",
            json={"description": "resume later", "tts_disk_cache": True},
        )

        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["job"]["id"], job.id)
        self.assertEqual(body["job"]["status"], "stopped")
        self.assertEqual(body["job"]["params"]["description"], "resume later")
        self.assertTrue(body["job"]["params"]["tts_disk_cache"])

    def test_registry_reload_reads_the_file_into_the_cached_job(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "error"
        job.error = "boom"
        job.progress = {"current_chapter": 269}
        self.registry.save(job)
        job.status = "running"
        job.error = None
        job.progress = {}

        reloaded = self.registry.reload(job.id)

        self.assertIs(reloaded, job)               # same object, refreshed state
        self.assertEqual(reloaded.status, "error")
        self.assertEqual(reloaded.error, "boom")
        self.assertEqual(reloaded.progress["current_chapter"], 269)

    def test_resume_clears_a_stale_stop_request(self):
        """Reported: "job c803063f auto stop when click resume".

        The stop flag used to live only in the job JSON, which the worker
        rewrites with its own copy on every progress event. A stale copy told
        the fresh run to stop seconds after Resume, so the run is started from
        a clean stop state and the marker file is removed.
        """
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        self.registry.request_stop(job)
        job.status = "stopped"
        self.registry.save(job)
        self.assertTrue(os.path.exists(
            os.path.join(self.registry.job_dir, f"{job.id}.stop")))
        self.assertTrue(self.registry.get(job.id).stop_requested)

        with mock.patch("pytb.runner.job_is_alive", return_value=False),              mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(started.call_count, 1)
        self.assertFalse(os.path.exists(
            os.path.join(self.registry.job_dir, f"{job.id}.stop")))
        self.assertFalse(self.registry.get(job.id).stop_requested)
        meta = self.registry.load_meta(job.id)
        self.assertFalse(meta["stop_requested"])
        self.assertEqual(meta["status"], "running")

    def test_resume_stopped_job(self):
        # Stop a job almost immediately, then press Resume: the resumed run must
        # pick the same job back up and finish it (continuing from the checkpoint)
        # rather than being stuck. Per-chapter checkpoint-skip is covered by
        # test_job_core.TestRunTranslationCore.test_checkpoint_written_and_resume.
        import time as _time
        import pytb.job as job_mod

        book = epub.EpubBook()
        book.set_identifier("webui-resume")
        book.set_title("Resume Test")
        book.set_language("en")
        ch1 = epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="en")
        ch1.content = b"<html><body><p>Hello world chapter one text</p></body></html>"
        ch2_paras = "".join(
            f"<p>Hello world chapter two number {i}</p>" for i in range(4)
        )
        ch2 = epub.EpubHtml(title="Ch2", file_name="ch2.xhtml", lang="en")
        ch2.content = ("<html><body>" + ch2_paras + "</body></html>").encode("utf-8")
        book.add_item(ch1)
        book.add_item(ch2)
        book.spine = ["nav", "ch1.xhtml", "ch2.xhtml"]
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub_path = os.path.join(self.tmp, "resume.epub")
        out_path = os.path.join(self.tmp, "resume.out.epub")
        epub.write_epub(epub_path, book, {})

        captured = {}

        class FastEngine(TranslationEngine):
            def supports_batch(self):
                return False

            def __init__(self):
                super().__init__(from_lang="EN", to_lang="VI")
                self.calls = 0

            def translate(self, text):
                self.calls += 1
                return text.replace("Hello", "Xin chào")

        def make_engine(*a, **k):
            eng = FastEngine()
            captured["eng"] = eng
            return eng

        self._orig_build = job_mod.build_engine
        try:
            job_mod.build_engine = make_engine
            job_id = self._post_job({
                    "engine": "openai",
                    "input": epub_path,
                    "output": out_path,
                    "from_chapter": "1",
                    "to_chapter": "2",
                    "from_lang": "EN",
                    "to_lang": "VI",
            })

            # Click Stop immediately (before the first chunk is translated).
            self.client.post(f"/api/jobs/{job_id}/stop")
            for _ in range(100):
                job = self.registry.get(job_id)
                if job and job.status in ("done", "error", "stopped"):
                    break
                _time.sleep(0.1)
            self.assertEqual(job.status, "stopped")
            self.assertEqual(captured["eng"].calls, 0)  # aborted before translating

            # Resume: the same job must continue and finish the translation.
            r = self.client.post(f"/api/jobs/{job_id}/resume")
            self.assertEqual(r.status_code, 200)
            for _ in range(100):
                job = self.registry.get(job_id)
                if job and job.status in ("done", "error", "stopped"):
                    break
                _time.sleep(0.1)
            self.assertEqual(job.status, "done")
            self.assertTrue(os.path.exists(out_path))
            # The resumed run actually translated the remaining chapters.
            self.assertGreater(captured["eng"].calls, 0)
            import zipfile

            with zipfile.ZipFile(out_path) as zf:
                names = [n for n in zf.namelist() if n.endswith("ch1.xhtml")]
                ch1_content = zf.read(names[0]).decode("utf-8") if names else ""
            self.assertIn("Xin chào", ch1_content)
        finally:
            job_mod.build_engine = self._orig_build

    def test_stale_running_job_marked_interrupted(self):
        # A job persisted as "running" (or "queued") belongs to a previous
        # process that is now dead; on load it must become "interrupted" so the
        # UI reflects reality instead of showing a stuck "running".
        import json as _json
        from pytb.registry import JobRegistry

        tmp = tempfile.mkdtemp()
        running_meta = {
            "id": "abc12345",
            "created_at": time.time(),
            "status": "running",
            "params": {"engine": "openai", "input": "x.epub", "output": "y.epub"},
            "progress": {},
            "result": None,
            "error": None,
            "stop_requested": False,
        }
        with open(os.path.join(tmp, "abc12345.json"), "w", encoding="utf-8") as f:
            _json.dump(running_meta, f)

        reg = JobRegistry(tmp)
        self.assertEqual(reg.get("abc12345").status, "interrupted")

        # A completed job must be left untouched.
        done_meta = dict(running_meta)
        done_meta["id"] = "def67890"
        done_meta["status"] = "done"
        with open(os.path.join(tmp, "def67890.json"), "w", encoding="utf-8") as f:
            _json.dump(done_meta, f)

        reg2 = JobRegistry(tmp)
        self.assertEqual(reg2.get("def67890").status, "done")

    def test_stop_aborts_job_early(self):
        # An EPUB with several paragraphs -> several chunks. A slow engine gives
        # the test time to click Stop between chunks; the job must abort early
        # (not translate every chunk) instead of running to completion.
        import time as _time

        book = epub.EpubBook()
        book.set_identifier("webui-stop")
        book.set_title("Stop Test")
        book.set_language("en")
        paras = "".join(
            f"<p>Hello world sample text number {i}</p>" for i in range(5)
        )
        ch = epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="en")
        ch.content = ("<html><body>" + paras + "</body></html>").encode("utf-8")
        book.add_item(ch)
        book.spine = ["nav", "ch1.xhtml"]
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub_path = os.path.join(self.tmp, "stop.epub")
        out_path = os.path.join(self.tmp, "stop.out.epub")
        epub.write_epub(epub_path, book, {})

        captured = {}

        class SlowEngine(TranslationEngine):
            def supports_batch(self):
                return False

            def __init__(self):
                super().__init__(from_lang="EN", to_lang="VI")
                self.calls = 0

            def translate(self, text):
                self.calls += 1
                _time.sleep(0.6)
                return text.replace("Hello", "Xin chào")

        def make_engine(*a, **k):
            eng = SlowEngine()
            captured["eng"] = eng
            return eng

        import pytb.job as job_mod

        self._orig_build = job_mod.build_engine
        job_mod.build_engine = make_engine

        try:
            job_id = self._post_job({
                    "engine": "openai",
                    "input": epub_path,
                    "output": out_path,
                    "from_chapter": "1",
                    "to_chapter": "1",
                    "from_lang": "EN",
                    "to_lang": "VI",
            })

            # Click Stop almost immediately, while the first chunk is translating.
            self.client.post(f"/api/jobs/{job_id}/stop")

            job = None
            for _ in range(100):
                job = self.registry.get(job_id)
                if job and job.status in ("done", "error", "stopped"):
                    break
                _time.sleep(0.1)

            self.assertIsNotNone(job)
            self.assertEqual(job.status, "stopped")
            # Stop fired before the later chunks ran (<= 1 chunk translated).
            self.assertLessEqual(captured["eng"].calls, 1)
        finally:
            job_mod.build_engine = self._orig_build

    def test_stream_sends_tail_only_and_keeps_disk_file(self):
        # A huge on-disk log must not flood the monitor: a fresh stream sends
        # only the newest LOG_TAIL_LINES, while the disk file stays complete.
        import json

        from pytb.registry import LOG_TAIL_LINES

        job = self.registry.create({"engine": "openai"})
        log_path = self.registry._log_path(job.id)
        total = LOG_TAIL_LINES + 200
        with open(log_path, "w", encoding="utf-8") as f:
            for i in range(total):
                f.write(f"line-{i:05d}\n")
        job.status = "done"
        self.registry.save(job)

        r = self.client.get(f"/api/jobs/{job.id}/stream")
        self.assertEqual(r.status_code, 200)
        received = []
        for raw in r.get_data(as_text=True).splitlines():
            if not raw.startswith("data: "):
                continue
            payload = json.loads(raw[len("data: "):])
            # The tail may arrive as single `line` events or batched
            # `log_batch` events (SSE batching keeps the monitor fast).
            if "line" in payload:
                received.append(payload["line"])
            elif payload.get("type") == "log_batch":
                received.extend(payload.get("lines") or [])
        self.assertEqual(len(received), LOG_TAIL_LINES)
        self.assertEqual(received[0], f"line-{total - LOG_TAIL_LINES:05d}")
        self.assertEqual(received[-1], f"line-{total - 1:05d}")

        # disk file untouched (full history kept)
        with open(log_path, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), total)

    def test_subprocess_worker_actually_runs_the_translation(self):
        """Regression: a resumed job died in the child with
        "ModuleNotFoundError: No module named 'registry'".

        The old flat layout had `registry.py` on sys.path; after the move to
        `src/pytb` the child must import `pytb.registry`. The stop test above
        could not catch it: it only asserts the job ends as "stopped", which is
        also true when the worker crashed before doing anything. This one waits
        for "done" and for the output file.
        """
        import time as _time

        import pytb.runner as cr_mod

        book = epub.EpubBook()
        book.set_identifier("subproc-ok")
        book.set_title("Subproc")
        book.set_language("en")
        paras = "".join(f"<p>Hello world number {i}</p>" for i in range(3))
        ch = epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="en")
        ch.content = ("<html><body>" + paras + "</body></html>").encode("utf-8")
        book.add_item(ch)
        book.spine = ["nav", "ch1.xhtml"]
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub_path = os.path.join(self.tmp, "subproc-ok.epub")
        out_path = os.path.join(self.tmp, "subproc-ok.out.epub")
        epub.write_epub(epub_path, book, {})

        saved = cr_mod._USE_PROCESS
        cr_mod._USE_PROCESS = True
        try:
            job = self.registry.create(
                {
                    "engine": "openai",
                    "input": epub_path,
                    "output": out_path,
                    "config_path": None,
                    "from_chapter": 1,
                    "to_chapter": 1,
                    "from_lang": "EN",
                    "to_lang": "VI",
                }
            )
            cr_mod.start_job(self.registry, job, engine=_SubprocEngine())

            status = None
            for _ in range(300):
                meta = self.registry.load_meta(job.id) or {}
                status = meta.get("status")
                if status in ("done", "error", "stopped"):
                    break
                _time.sleep(0.1)
            self.assertEqual(status, "done", (self.registry.load_meta(job.id) or {}).get("error"))
            self.assertTrue(os.path.exists(out_path), "the child wrote the translated book")
            proc = cr_mod._PROCS.get(job.id)
            if proc is not None:
                proc.join(timeout=5)
        finally:
            cr_mod._USE_PROCESS = saved

    def test_subprocess_stop(self):
        # The worker runs in a real multiprocessing.Process; pressing Stop must
        # terminate() it instantly and mark the job "stopped". The child's
        # finally block does not run on terminate(), so the app finalizes the
        # status from the persisted JSON.
        import time as _time
        import pytb.runner as cr_mod

        book = epub.EpubBook()
        book.set_identifier("webui-subproc")
        book.set_title("Subproc Stop Test")
        book.set_language("en")
        paras = "".join(
            f"<p>Hello world sample text number {i}</p>" for i in range(5)
        )
        ch = epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="en")
        ch.content = ("<html><body>" + paras + "</body></html>").encode("utf-8")
        book.add_item(ch)
        book.spine = ["nav", "ch1.xhtml"]
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub_path = os.path.join(self.tmp, "subproc.epub")
        out_path = os.path.join(self.tmp, "subproc.out.epub")
        epub.write_epub(epub_path, book, {})

        saved = cr_mod._USE_PROCESS
        cr_mod._USE_PROCESS = True
        try:
            job = self.registry.create(
                {
                    "engine": "openai",
                    "input": epub_path,
                    "output": out_path,
                    "config_path": None,
                    "from_chapter": 1,
                    "to_chapter": 1,
                    "from_lang": "EN",
                    "to_lang": "VI",
                }
            )
            # Inject the engine directly so the spawned child does not need to
            # build a real (networked) engine.
            cr_mod.start_job(self.registry, job, engine=_SubprocSlowEngine())

            # Wait until the subprocess worker is actually alive.
            for _ in range(100):
                proc = cr_mod._PROCS.get(job.id)
                if proc is not None and proc.is_alive():
                    break
                _time.sleep(0.05)

            # Keep a reference: job_stop pops it from _PROCS after terminating.
            proc = cr_mod._PROCS.get(job.id)
            rv = self.client.post(f"/api/jobs/{job.id}/stop")
            self.assertEqual(rv.status_code, 200)

            if proc is not None:
                proc.join(timeout=5)
                self.assertFalse(proc.is_alive(), "subprocess worker was not terminated")

            # Status must end as "stopped", not stuck "running".
            for _ in range(100):
                meta = self.registry.load_meta(job.id)
                if meta and meta.get("status") in ("done", "error", "stopped"):
                    break
                _time.sleep(0.1)
            self.assertEqual(self.registry.load_meta(job.id)["status"], "stopped")
        finally:
            cr_mod._USE_PROCESS = saved
