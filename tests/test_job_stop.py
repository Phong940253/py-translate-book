"""Stop requests: a marker file, not just a flag inside the job JSON.

Reported: a resumed job "auto stopped" seconds after clicking Resume. The stop
flag lived only in the job JSON, which the worker rewrites with its own copy on
every progress event — so a stale copy (an old Stop, the flag read before the
resume, another server's in-memory job) could either kill a fresh run or be
erased by the next save.
"""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from webui import core_runner
from pytb.registry import JobRegistry


class TestStopMarker(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pytb-stop-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.registry = JobRegistry(self.dir, relabel_stale=False)
        self.addCleanup(self.registry.clear_stop_request, "x")

    def _job(self):
        return self.registry.create({"engine": "openai", "input": "a.epub",
                                     "output": "a.out.epub"})

    def _run(self, job, fake, should_stop=None, launched=None):
        worker = threading.Thread(
            target=core_runner._run,
            args=(self.registry, job, dict(job.params)),
            kwargs={"should_stop": should_stop,
                    "launched": time.time() if launched is None else launched},
            daemon=True,
        )
        with mock.patch.object(core_runner, "run_translation", fake):
            worker.start()
            worker.join(10)
        self.assertFalse(worker.is_alive(), "worker did not finish")
        return job

    # -- the reported bug ---------------------------------------------------
    def test_a_stale_stop_flag_does_not_kill_a_resumed_job(self):
        """The previous run was stopped; resuming starts clean."""
        job = self._job()
        self.registry.request_stop(job)          # old Stop, marker + flag
        self.assertTrue(self.registry.stop_requested_now(job.id))
        job.status = "stopped"
        self.registry.save(job)

        seen = {}

        def fake(_config, progress_cb=None, should_stop=None, engine_obj=None,
             **_kwargs):
            seen["stopped_at_start"] = bool(should_stop and should_stop())
            progress_cb("chapter_done", {"chapter_number": 1})
            return {"chapters": 1}

        # What the endpoints do on resume, then the worker takes over.
        job.stop_requested = False
        self.registry.clear_stop_request(job.id)
        job.status = "stopped"
        self.registry.save(job)
        self._run(job, fake)
        self.assertFalse(seen["stopped_at_start"],
                         "the resumed run inherited a stop request")
        self.assertEqual(job.status, "done")

    def test_the_worker_clears_a_leftover_marker_on_start(self):
        """Even if an old marker survived a resume, the run starts clean."""
        job = self._job()
        stale = time.time() - 60
        with open(self.registry._stop_path(job.id), "w", encoding="utf-8") as f:
            f.write(str(stale))

        seen = {}

        def fake(_config, progress_cb=None, should_stop=None, engine_obj=None,
                 **_kwargs):
            seen["stop"] = bool(should_stop())
            return {}

        self._run(job, fake)
        self.assertFalse(seen["stop"])
        self.assertEqual(job.status, "done")
        self.assertFalse(os.path.exists(self.registry._stop_path(job.id)))

    def test_a_stop_pressed_right_after_start_is_honoured(self):
        """Stop must still work: only requests older than the launch are stale."""
        job = self._job()
        launched = time.time()
        time.sleep(0.01)
        self.registry.request_stop(job)

        seen = {}

        def fake(_config, progress_cb=None, should_stop=None, engine_obj=None,
                 **_kwargs):
            seen["stop"] = bool(should_stop())
            if should_stop():
                raise core_runner._TranslationStopped()
            return {}

        self._run(job, fake, launched=launched)
        self.assertTrue(seen["stop"])
        self.assertEqual(job.status, "stopped")

    def test_a_stop_pressed_while_running_is_not_lost(self):
        """The worker's own saves write stop_requested=False; the marker keeps
        the request alive, which is what the process worker reads."""
        job = self._job()
        started = threading.Event()

        def fake(_config, progress_cb=None, should_stop=None, engine_obj=None,
             **_kwargs):
            started.set()
            deadline = time.time() + 5
            while time.time() < deadline:
                if should_stop and should_stop():
                    raise core_runner._TranslationStopped()
                progress_cb("chunk_progress", {"chapter_number": 1})
                time.sleep(0.02)
            return {}

        worker = threading.Thread(
            target=core_runner._run,
            args=(self.registry, job, dict(job.params)),
            kwargs={"should_stop": lambda: self.registry.stop_requested_now(job.id)},
            daemon=True,
        )
        with mock.patch.object(core_runner, "run_translation", fake):
            worker.start()
            self.assertTrue(started.wait(5))
            # The worker's next progress save writes its own copy of the flag.
            job_from_disk = self.registry.get(job.id)
            job_from_disk.stop_requested = False
            self.registry.save(job_from_disk)
            self.registry.request_stop(job)
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(job.status, "stopped")
        self.assertIn("Job stopped", "\n".join(job.log_lines))

    def test_the_stop_endpoint_marks_the_job_for_a_resumed_run(self):
        job = self._job()
        job.status = "stopped"
        self.registry.save(job)
        self.assertFalse(self.registry.stop_requested_now(job.id))
        self.registry.request_stop(job)
        self.assertTrue(self.registry.stop_requested_now(job.id))
        self.assertTrue(self.registry.load_meta(job.id)["stop_requested"])
        self.registry.clear_stop_request(job.id)
        self.assertFalse(self.registry.stop_requested_now(job.id))

    def test_a_stop_marker_older_than_the_run_is_ignored(self):
        """Regression: a resurrected marker stopped every resumed job.

        `migrate_jobs` used to copy `.stop` files back into the live folder with
        `copy2`, keeping the old mtime; the subprocess worker then asked
        "is a stop requested?" without looking at *when*. Only a request made
        after the run started may stop it.
        """
        job = self._job()
        launched = time.time()
        stale = launched - 120

        def fake(_config, progress_cb=None, should_stop=None, engine_obj=None,
                 **_kwargs):
            # The marker reappears mid-run, as the migration copy would do.
            with open(self.registry._stop_path(job.id), "w", encoding="utf-8") as f:
                f.write(str(stale))
            assert should_stop() is False, "an old marker stopped a new run"
            os.remove(self.registry._stop_path(job.id))
            with open(self.registry._stop_path(job.id), "w", encoding="utf-8") as f:
                f.write(str(time.time()))
            assert should_stop() is True, "a Stop pressed during the run was lost"
            raise core_runner._TranslationStopped()

        self._run(
            job, fake, launched=launched,
            should_stop=lambda: self.registry.stop_requested_after(job.id, launched),
        )
        self.assertEqual(job.status, "stopped")

    def test_deleting_a_job_removes_its_stop_marker(self):
        job = self._job()
        self.registry.request_stop(job)
        marker = self.registry._stop_path(job.id)
        self.assertTrue(os.path.exists(marker))
        self.registry.delete(job.id)
        self.assertFalse(os.path.exists(marker))
        self.assertFalse(self.registry.stop_requested_now(job.id))

    # -- the job file itself ------------------------------------------------
    def test_a_job_file_is_replaced_atomically(self):
        """A reader polling the JSON must never see a half-written file."""
        job = self._job()
        job.progress = {"current_chapter": 1}
        self.registry.save(job)
        good = open(self.registry._meta_path(job.id), encoding="utf-8").read()

        job.progress = {"current_chapter": 2}
        boom = mock.Mock(side_effect=OSError("disk full"))
        with mock.patch("pytb.registry.json.dump", boom):
            self.registry.save(job)          # must not raise

        # The old, complete record is still there and still parses.
        now = open(self.registry._meta_path(job.id), encoding="utf-8").read()
        self.assertEqual(now, good)
        self.assertEqual(json.loads(now)["progress"]["current_chapter"], 1)
        leftovers = [n for n in os.listdir(self.dir) if n.endswith(".tmp")]
        self.assertEqual(leftovers, [], f"temp files left behind: {leftovers}")


if __name__ == "__main__":
    unittest.main()
