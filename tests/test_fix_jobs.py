"""Regressions for job records, accounts, config keys and cloned voices.

Every case here lost something the user had: an account, a session, a finished
status, the progress of a stopped job, or an API key.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pytb import config, paths, runner, users
from pytb.registry import JobRegistry
from pytb.tts import voicestore


class _TempCase(unittest.TestCase):
    """A scratch folder, and patches that end with the test."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fix_jobs_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def refuse_reads(self, path):
        """Make every open-for-reading of ``path`` fail, as a locked file does."""
        real = open

        def fake(name, mode="r", *args, **kwargs):
            if str(name) == path and "r" in mode:
                raise PermissionError(13, "locked", path)
            return real(name, mode, *args, **kwargs)

        return mock.patch("builtins.open", fake)


class UsersFileTest(_TempCase):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp, "users.json")
        self.patch(paths, "USERS_PATH", self.path)
        self.patch(users, "SCRYPT_N", 2)
        self.owner = users.create_user("owner", "secret1", users.OWNER)

    def test_an_unreadable_file_is_never_saved_as_empty(self):
        with self.refuse_reads(self.path):
            with self.assertRaises(users.UsersFileError):
                users.create_session(self.owner["id"])
            with self.assertRaises(users.UsersFileError):
                users.create_user("second", "secret1")
        self.assertEqual(len(users.load()["users"]), 1)

    def test_a_damaged_file_is_left_for_the_owner_to_repair(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write('{"users": {"u_1"')
        self.assertFalse(users.configured())
        with self.assertRaises(users.UsersFileError):
            users.create_user("second", "secret1")
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), '{"users": {"u_1"')

    def test_concurrent_logins_all_keep_their_session(self):
        tokens = []
        start = threading.Barrier(8)

        def login():
            start.wait()
            tokens.append(users.create_session(self.owner["id"]))

        threads = [threading.Thread(target=login) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(tokens), 8)
        self.assertTrue(all(users.session_user(token) for token in tokens))
        self.assertEqual(os.listdir(self.tmp), ["users.json"])


class JobRecordTest(_TempCase):
    def setUp(self):
        super().setUp()
        self.dir = os.path.join(self.tmp, "jobs")
        self.legacy = os.path.join(self.tmp, "legacy")
        self.patch(paths, "job_dirs", lambda: (self.dir, self.legacy))
        self.registry = JobRegistry(self.dir)

    def test_the_final_status_waits_for_a_reader(self):
        job = self.registry.create({})
        real, calls = os.replace, []

        def locked_twice(src, dst):
            calls.append(dst)
            if len(calls) < 3:
                raise PermissionError(13, "in use", dst)
            return real(src, dst)

        job.status = "done"
        with mock.patch("os.replace", locked_twice):
            self.registry.save(job)
        self.assertEqual(self.registry.load_meta(job.id)["status"], "done")

    def test_a_record_that_cannot_be_saved_is_reported(self):
        job = self.registry.create({})
        with mock.patch("pytb.registry.replace_with_retry",
                        side_effect=OSError("still locked")):
            with self.assertLogs(level="WARNING") as logs:
                self.registry.save(job)
        self.assertIn(job.id, logs.output[0])
        self.assertFalse([n for n in os.listdir(self.dir) if n.endswith(".tmp")])

    def test_stop_keeps_the_progress_the_worker_saved(self):
        job = self.registry.create({})
        worker = JobRegistry(self.dir, relabel_stale=False)
        mine = worker.get(job.id)
        mine.status, mine.worker_pid = "running", os.getpid() + 1
        worker.record_event(mine, "job_started", {"start": 1, "end": 9})
        worker.record_event(mine, "chapter_done", {"chapter_number": 4})

        self.registry.request_stop(job)
        meta = self.registry.load_meta(job.id)
        self.assertEqual(meta["progress"]["last_completed"], 4)
        self.assertTrue(meta["stop_requested"])
        job.status = "stopped"              # what the stop route saves next
        self.registry.save(job)
        self.assertEqual(
            self.registry.load_meta(job.id)["progress"]["last_completed"], 4)

    def test_a_worker_does_not_rewrite_the_other_records(self):
        self.registry.create({})
        with mock.patch.object(JobRegistry, "save") as save:
            JobRegistry(self.dir, relabel_stale=False)
        save.assert_not_called()

    def test_a_deleted_job_does_not_come_back_from_the_legacy_folder(self):
        os.makedirs(self.legacy)
        for ext, text in ((".json", '{"id": "old1", "status": "done"}'), (".log", "x")):
            with open(os.path.join(self.legacy, "old1" + ext), "w") as handle:
                handle.write(text)
        first = JobRegistry(self.dir)
        self.assertIsNotNone(first.get("old1"))
        self.assertTrue(first.delete("old1"))
        self.assertIsNone(JobRegistry(self.dir).get("old1"))

    def test_an_isolated_registry_leaves_the_legacy_folder_alone(self):
        os.makedirs(self.legacy)
        kept = os.path.join(self.legacy, "old1.json")
        with open(kept, "w") as handle:
            json.dump({"id": "old1", "status": "done"}, handle)
        JobRegistry(os.path.join(self.tmp, "other")).delete("old1")
        self.assertTrue(os.path.exists(kept))


class PreRenderDrainTest(unittest.TestCase):
    """``stop()`` after a good run lets the queued chapters finish."""

    def _prerender(self, should_stop):
        prerender = runner.TtsPreRender("out.epub", should_stop, lambda _line: None)
        self.release = threading.Event()
        self.cancelled = threading.Event()

        def pool():
            while not (self.release.is_set() or self.cancelled.is_set()):
                self.release.wait(0.01)

        prerender.request_stop = self.cancelled.set
        prerender._thread = threading.Thread(target=pool, daemon=True)
        prerender._thread.start()
        return prerender

    def test_a_finished_translation_drains(self):
        prerender = self._prerender(lambda: False)
        cancelled_early = []

        def finish():
            cancelled_early.append(self.cancelled.is_set())
            self.release.set()

        threading.Timer(0.2, finish).start()
        prerender.signal_finished()
        prerender.stop()
        self.assertEqual(cancelled_early, [False])

    def test_a_stop_request_ends_the_drain(self):
        prerender = self._prerender(lambda: True)
        prerender.signal_finished()
        prerender.stop()
        self.assertTrue(self.cancelled.is_set())
        self.assertFalse(prerender._thread.is_alive())

    def test_a_failed_translation_cancels_at_once(self):
        prerender = self._prerender(lambda: False)
        prerender.stop()
        self.assertTrue(self.cancelled.is_set())


class MaskedKeyTest(_TempCase):
    def test_a_renamed_provider_cannot_save_the_mask_as_its_key(self):
        path = os.path.join(self.tmp, "config.yaml")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("groq:\n  api_key: REAL\n")
        with self.assertRaises(ValueError):
            config.save_config_text("groq2:\n  api_key: '********'\n", path)
        self.assertEqual(config.load_config(path)["groq"]["api_key"], "REAL")
        config.save_config_text("groq:\n  api_key: '********'\n  model: m\n", path)
        self.assertEqual(config.load_config(path)["groq"],
                         {"api_key": "REAL", "model": "m"})


class VoiceManifestTest(_TempCase):
    def setUp(self):
        super().setUp()
        self.patch(paths, "VOICES_DIR", self.tmp)
        # The clip rules have their own tests; here only the bookkeeping counts.
        self.patch(voicestore, "_normalize", lambda payload: (payload, 3.0, 48000))

    def test_an_unreadable_manifest_is_not_replaced(self):
        voicestore.add_voice("One", b"aaaa", lambda *_a: None)
        with self.refuse_reads(voicestore.manifest_path()):
            with self.assertRaises(voicestore.VoiceError):
                voicestore.add_voice("Two", b"bbbb", lambda *_a: None)
        self.assertEqual([v["label"] for v in voicestore.list_voices()], ["One"])

    def test_two_uploads_at_once_are_both_kept(self):
        both = threading.Barrier(2)
        threads = [threading.Thread(
            target=voicestore.add_voice,
            args=(label, label.encode(), lambda *_a: both.wait(5)))
            for label in ("One", "Two")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual([v["label"] for v in voicestore.list_voices()], ["One", "Two"])

    def test_a_failed_re_add_keeps_the_stored_clip(self):
        voice = voicestore.add_voice("One", b"aaaa", lambda *_a: None)

        def reject(*_args):
            raise RuntimeError("model busy")

        with self.assertRaises(voicestore.VoiceError):
            voicestore.add_voice("One", b"aaaa", reject)
        self.assertTrue(os.path.isfile(voicestore.voice_path(voice["id"])))


if __name__ == "__main__":
    unittest.main()
