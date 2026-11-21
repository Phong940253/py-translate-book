"""Per-chapter logs: the file that answers "what happened to chapter 371".

The job log carries no chapter numbers and is capped to its newest lines, so on
a 670-chapter book the early chapters are gone by the time anyone asks. These
tests pin the chaplog contract: one file per chapter under
``<job_dir>/<job_id>.ch/<nnnn>.log``, a reader that refuses path-building
chapter numbers, and the HTTP route the job page calls to show one chapter.
"""

from __future__ import annotations

import os
import tempfile
import unittest

from tests.web_support import WebUITestCase  # noqa: F401  (sets PYTB_JOB_DIR first)

from pytb.chaplog import KEEP_LINES, ChapterLog, chapter_path


class TestChapterLogFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.log = ChapterLog(self.dir, "job1")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def test_records_land_in_the_selected_chapter_file(self):
        self.log.select(371, "Chương 371: thử kiềm chế")
        self.log.write("Segment is still 22% Chinese — retrying")
        self.log.select(372)
        self.log.write("chapter 372 line")

        text = self.log.read(371) or ""
        self.assertIn("--- chapter 371: Chương 371: thử kiềm chế ---", text)
        self.assertIn("still 22% Chinese", text)
        self.assertNotIn("chapter 372 line", text)
        self.assertIn("chapter 372 line", self.log.read(372) or "")

    def test_clear_stops_filing_records(self):
        self.log.select(1)
        self.log.clear()
        self.log.write("orphan line")
        self.assertIsNone(self.log.read(1))

    def test_no_selection_writes_nothing(self):
        self.log.write("before select")
        self.assertEqual(self.log.chapters(), [])

    def test_refuses_chapter_numbers_that_cannot_be_filenames(self):
        for bad in (0, -3, "x", None):
            self.assertIsNone(chapter_path(self.dir, "job1", bad))
        self.assertIsNone(chapter_path(self.dir, "../../etc", 1))
        self.assertTrue(chapter_path(self.dir, "job1", 371).endswith("0371.log"))

    def test_chapters_lists_existing_files_in_order(self):
        # Opening a chapter writes its header line, so every selected chapter
        # has a file; a chapter that never logged anything has none.
        for n in (372, 9, 371):
            self.log.select(n, f"chương {n}")
        self.assertEqual(self.log.chapters(), [9, 371, 372])

    def test_read_is_none_without_a_file(self):
        self.assertIsNone(self.log.read(371))

    def test_remove_drops_the_folder(self):
        self.log.select(371)
        self.log.remove()
        self.assertEqual(self.log.chapters(), [])
        self.assertFalse(os.path.isdir(os.path.join(self.dir, "job1.ch")))

    def test_trim_keeps_the_newest_lines_only(self):
        self.log.select(371, "Chương 371")
        path = chapter_path(self.dir, "job1", 371)
        total = KEEP_LINES + 1200
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(f"line {i}" for i in range(total)) + "\n")
        self.log._trim(path)
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(len(lines), KEEP_LINES)
        self.assertEqual(lines[-1], f"line {total - 1}")


class TestChapterModelIO(unittest.TestCase):
    """The ``<nnnn>.io.log`` file: full prompt/answer, separate from warnings."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.log = ChapterLog(self.dir, "job1")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_recorded_blocks_hold_the_full_text(self):
        from pytb.logging_utils import set_text_sink

        set_text_sink(self.log.write_io)
        try:
            self.log.select(371)
            from pytb.logging_utils import log_text
            paragraph = "顾嘉儿指指手机：“你这条回答……" * 5       # > the 1000-char preview
            log_text("OPENAI_USER_INPUT", paragraph)
            log_text("AI_RESPONSE", "Xong.")
            self.log.clear()
            log_text("WEBAI_INPUT", "outside the chapter")
        finally:
            set_text_sink(None)

        text = self.log.read_io(371) or ""
        self.assertIn(f"=== OPENAI_USER_INPUT ({len(paragraph)} chars) ===", text)
        self.assertIn(paragraph, text)                  # full, not the preview
        self.assertIn("=== AI_RESPONSE (5 chars) ===", text)
        self.assertNotIn("outside the chapter", text)
        # The sink is off again: nothing else was written anywhere.
        self.assertIsNone(self.log.read_io(372))

    def test_write_io_works_without_the_sink_installed(self):
        self.log.select(1)
        self.log.write_io("OPENAI_USER_INPUT", "text directly")
        text = self.log.read_io(1) or ""
        self.assertIn("=== OPENAI_USER_INPUT (13 chars) ===", text)

    def test_io_file_goes_with_the_rest_when_the_job_is_deleted(self):
        from pytb.chaplog import chapter_io_path

        self.log.select(1)
        self.log.write_io("OPENAI_USER_INPUT", "x")
        self.assertTrue(os.path.exists(chapter_io_path(self.dir, "job1", 1)))
        self.log.remove()
        self.assertFalse(os.path.exists(chapter_io_path(self.dir, "job1", 1)))

    def test_registry_serves_io_on_demand(self):
        import shutil
        import tempfile

        from pytb.registry import JobRegistry

        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        registry = JobRegistry(folder)
        job = registry.create({"engine": "openai", "input": "in.epub"})
        log = registry.chapter_log(job.id)
        log.select(7)
        log.write_io("OPENAI_SYSTEM_PROMPT", "dịch sách ngôn tình…")

        io_text = registry.read_chapter_io(job.id, 7)
        self.assertIn("OPENAI_SYSTEM_PROMPT", io_text or "")
        # The warning log stays a separate file with nothing of the prompt in it.
        self.assertIsNone(registry.read_chapter_log(job.id, 7))


class TestWorkerWiresTheIOSink(unittest.TestCase):
    """``_run`` must install the sink, so a real job produces the I/O file."""

    def test_a_translated_chapter_gets_a_prompt_and_answer_file(self):
        import shutil
        import tempfile

        from tests.web_support import StubEngine, _make_epub
        from pytb.logging_utils import log_text
        from pytb.registry import JobRegistry
        from pytb.runner import _run

        class TalkativeEngine(StubEngine):
            """Stands in for a real engine: it logs what it sent and got back."""

            def translate(self, text):
                log_text("TEST_SYSTEM_PROMPT", "Bạn là dịch giả truyện.")
                log_text("TEST_USER_INPUT", text)
                output = text.replace("Hello", "Xin chào").replace("world", "thế giới")
                log_text("TEST_AI_RESPONSE", output)
                return output

        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        src = os.path.join(folder, "in.epub")
        out = os.path.join(folder, "out.epub")
        _make_epub(src)          # one chapter, 'Hello world'
        registry = JobRegistry(os.path.join(folder, "jobs"))
        job = registry.create({"engine": "openai", "input": src, "output": out})

        _run(registry, job, {
            "input": src,
            "output": out,
            "engine": "openai",
            "from_chapter": 1,
            "to_chapter": 1,
            "from_lang": "EN",
            "to_lang": "VI",
        }, engine=TalkativeEngine())

        self.assertEqual(job.status, "done", job.error)
        io_text = registry.read_chapter_io(job.id, 1) or ""
        self.assertIn("TEST_SYSTEM_PROMPT", io_text)
        self.assertIn("TEST_USER_INPUT", io_text)
        self.assertIn("TEST_AI_RESPONSE", io_text)
        self.assertIn("Xin chào", io_text)          # the answer, not a summary
        # A chapter that was never translated has no I/O file.
        self.assertIsNone(registry.read_chapter_io(job.id, 2))
        # The sink is cleared again: nothing leaks into a later job.
        from pytb.logging_utils import set_text_sink as _set
        from pytb import logging_utils
        self.assertIsNone(logging_utils._TEXT_SINK)
        _set(None)


class TestJobLogHandlerTee(unittest.TestCase):
    """The job log handler is what makes chaplog a *tee*, not a second code path."""

    def test_records_are_filed_under_the_selected_chapter(self):
        import logging
        import shutil
        import tempfile

        from pytb.registry import JobRegistry
        from pytb.runner import JobLogHandler

        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        registry = JobRegistry(folder)
        job = registry.create({"engine": "openai", "input": "in.epub"})
        chapter_log = registry.chapter_log(job.id)
        handler = JobLogHandler(job, registry, chapter_log)
        logger = logging.getLogger("pytb.test.chaplog")
        logger.setLevel(logging.WARNING)
        logger.propagate = False
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)

        chapter_log.select(371, "Chương 371: thử kiềm chế")
        logger.warning("Untranslated Chinese remains | source_cjk=78")
        chapter_log.clear()
        logger.warning("after the chapter ended")

        text = registry.read_chapter_log(job.id, 371) or ""
        self.assertIn("--- chapter 371: Chương 371: thử kiềm chế ---", text)
        self.assertIn("Untranslated Chinese remains", text)
        self.assertNotIn("after the chapter ended", text)
        # The job log still gets everything, chapter or not.
        self.assertIn("after the chapter ended", "\n".join(job.log_lines))


class TestChapterLogAPI(WebUITestCase):
    """The job page reads one chapter through ``/api/jobs/<id>/chapters/<n>/log``."""

    def _job(self):
        return self.registry.create({
            "engine": "openai",
            "input": self.src,
            "output": self.out,
            "from_lang": "English",
            "to_lang": "Vietnamese",
        })

    def test_returns_the_chapter_text_and_its_line_count(self):
        job = self._job()
        log = self.registry.chapter_log(job.id)
        log.select(371, "Chương 371")
        log.write("Untranslated Chinese remains | source_cjk=78")

        body = self.client.get(f"/api/jobs/{job.id}/chapters/371/log").get_json()
        self.assertTrue(body["present"])
        self.assertEqual(body["chapter"], 371)
        self.assertEqual(body["lines"], 2)
        self.assertIn("Untranslated Chinese remains", body["text"])

    def test_a_chapter_without_a_log_is_a_normal_answer(self):
        job = self._job()
        response = self.client.get(f"/api/jobs/{job.id}/chapters/371/log")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["present"])
        self.assertEqual(response.get_json()["text"], "")

    def test_part_io_returns_the_model_prompt_and_answer(self):
        job = self._job()
        log = self.registry.chapter_log(job.id)
        log.select(371)
        log.write("Untranslated Chinese remains")
        log.write_io("OPENAI_USER_INPUT", "原文本段落")
        log.write_io("AI_RESPONSE", "Đoạn đã dịch.")

        body = self.client.get(
            f"/api/jobs/{job.id}/chapters/371/log?part=io").get_json()
        self.assertEqual(body["part"], "io")
        self.assertTrue(body["present"])
        self.assertIn("OPENAI_USER_INPUT", body["text"])
        self.assertIn("Đoạn đã dịch.", body["text"])
        self.assertNotIn("Untranslated Chinese remains", body["text"])
        self.assertGreater(body["chars"], 0)

        warnings = self.client.get(
            f"/api/jobs/{job.id}/chapters/371/log").get_json()
        self.assertEqual(warnings["part"], "log")
        self.assertNotIn("Đoạn đã dịch.", warnings["text"])

    def test_an_unknown_part_is_rejected(self):
        job = self._job()
        response = self.client.get(
            f"/api/jobs/{job.id}/chapters/1/log?part=secrets")
        self.assertEqual(response.status_code, 400)

    def test_unknown_job_and_bad_id_are_404(self):
        self._job()
        self.assertEqual(
            self.client.get("/api/jobs/nosuchjob/chapters/371/log").status_code, 404)
        # An id that could escape the job dir is rejected at the HTTP gate.
        self.assertIn(
            self.client.get("/api/jobs/..%5C..%5Cx/chapters/371/log").status_code,
            (400, 404))

    def test_chapter_list_marks_which_chapters_have_a_log(self):
        job = self._job()
        rows = self.client.get(f"/api/jobs/{job.id}/chapters").get_json()["chapters"]
        self.assertTrue(rows, "the fixture EPUB has one chapter")
        self.assertFalse(rows[0]["has_log"])

        log = self.registry.chapter_log(job.id)
        log.select(1, "Chương 1")
        log.write("Segment 53 looks cut off — retrying")
        rows = self.client.get(f"/api/jobs/{job.id}/chapters").get_json()["chapters"]
        self.assertTrue(rows[0]["has_log"])


if __name__ == "__main__":
    unittest.main()
