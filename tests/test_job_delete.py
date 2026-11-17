"""Deleting a job only forgets the job — never the translated book.

Covers the registry primitive (metadata + log removed, output EPUB /
checkpoint / rules untouched) so `DELETE /api/v2/jobs/<id>` and the classic
`/jobs/<id>/delete` form can never delete a user's book by accident.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from webui.jobs import JobRegistry


class TestJobDelete(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.registry = JobRegistry(self.tmp, relabel_stale=False)
        self.book = os.path.join(self.tmp, "book.epub")
        for name in ("book.epub", "book.epub.checkpoint.json", "book.rules.json"):
            with open(os.path.join(self.tmp, name), "w", encoding="utf-8") as fh:
                fh.write("data")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def _job(self, **params):
        job = self.registry.create({"input": self.book, "output": self.book, **params})
        self.registry.append_log(job, "hello")
        return job

    def test_delete_removes_record_and_log(self):
        job = self._job()
        meta_path = os.path.join(self.tmp, job.id + ".json")
        log_path = os.path.join(self.tmp, job.id + ".log")
        self.assertTrue(os.path.exists(meta_path))
        self.assertTrue(os.path.exists(log_path))

        self.assertTrue(self.registry.delete(job.id))

        self.assertIsNone(self.registry.get(job.id))
        self.assertFalse(os.path.exists(meta_path))
        self.assertFalse(os.path.exists(log_path))
        self.assertNotIn(job.id, [j.id for j in self.registry.all()])

    def test_delete_keeps_the_book_and_its_artifacts(self):
        job = self._job()
        self.registry.delete(job.id)
        for name in ("book.epub", "book.epub.checkpoint.json", "book.rules.json"):
            self.assertTrue(os.path.exists(os.path.join(self.tmp, name)), name)

    def test_deleted_job_does_not_come_back_after_reload(self):
        job = self._job()
        self.registry.delete(job.id)
        reloaded = JobRegistry(self.tmp, relabel_stale=False)
        self.assertIsNone(reloaded.get(job.id))

    def test_delete_unknown_job_reports_false(self):
        self.assertFalse(self.registry.delete("doesnotexist"))

    def test_delete_is_idempotent(self):
        job = self._job()
        self.assertTrue(self.registry.delete(job.id))
        self.assertFalse(self.registry.delete(job.id))

    def test_other_jobs_are_untouched(self):
        keep = self._job()
        drop = self._job()
        self.registry.delete(drop.id)
        self.assertIsNotNone(self.registry.get(keep.id))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, keep.id + ".json")))


class TestDeleteApiShape(unittest.TestCase):
    """The API refuses to delete a job whose worker is still alive.

    Checked by reading the source (no Flask import) so the test runs anywhere.
    """

    def test_running_status_is_guarded(self):
        import pathlib

        here = pathlib.Path(__file__).resolve().parent.parent
        source = (here / "webui" / "app_v2.py").read_text(encoding="utf-8")
        start = source.index('@app.delete("/api/v2/jobs/<job_id>")')
        end = source.index('@app.post("/api/v2/jobs/<job_id>/resume")')
        handler = source[start:end]
        self.assertIn("registry.delete(job_id)", handler)
        self.assertIn('("running", "queued")', handler)
        self.assertIn("409", handler)


if __name__ == "__main__":
    unittest.main()
