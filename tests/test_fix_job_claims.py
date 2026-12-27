"""One job, one worker: claims across threads, server processes and crashes."""

import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pytb import runner
from pytb.registry import JobRegistry, pid_alive
from pytb.runclaim import process_started

_SPAWN = multiprocessing.get_context("spawn")


def _claim_from_a_server(job_dir, job_id, go, results, leave):
    """Child process: another server that tries to claim, then stays alive."""
    registry = JobRegistry(job_dir)
    go.wait(30)
    results.put(registry.claim_run(job_id))
    leave.wait(30)


def _exit_at_once():
    """A worker that dies before it reaches any of our code."""
    os._exit(3)


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", ""])
    proc.wait()
    return proc.pid


class ClaimTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="fix_claims_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.registry = JobRegistry(self.dir)
        self.job = self.registry.create({"output": "x.epub"})

    def _record(self, **fields):
        for name, value in fields.items():
            setattr(self.job, name, value)
        self.registry.save(self.job)

    def _wait_until_free(self):
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.registry.claim_run(self.job.id):
                return True
            time.sleep(0.02)
        return False

    # -- exactly one winner -------------------------------------------------
    def test_many_threads_one_winner(self):
        second = JobRegistry(self.dir)
        start, won = threading.Barrier(16), []

        def attempt(registry):
            start.wait()
            won.append(registry.claim_run(self.job.id))

        threads = [threading.Thread(target=attempt, args=(reg,))
                   for reg in (self.registry, second) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((len(won), won.count(True)), (16, 1))

    def test_many_servers_one_winner_and_a_dead_owner_is_replaced(self):
        go, leave, results = _SPAWN.Event(), _SPAWN.Event(), _SPAWN.Queue()
        procs = [_SPAWN.Process(target=_claim_from_a_server,
                                args=(self.dir, self.job.id, go, results, leave))
                 for _ in range(4)]
        for proc in procs:
            proc.start()
        go.set()
        won = [results.get(timeout=30) for _ in procs]
        self.assertEqual(won.count(True), 1)
        self.assertFalse(self.registry.claim_run(self.job.id))
        # A server loading now must respect the claim: no PID is recorded yet.
        self._record(status="queued")
        self.assertEqual(JobRegistry(self.dir).get(self.job.id).status, "queued")
        leave.set()                     # they exit without releasing: a crash
        for proc in procs:
            proc.join()
        self.assertTrue(self.registry.claim_run(self.job.id))

    # -- never stuck --------------------------------------------------------
    def test_release_frees_the_job_but_not_a_later_claim(self):
        self.assertTrue(self.registry.claim_run(self.job.id))
        old = self.registry.claim_token(self.job.id)
        self.registry.release_run(self.job.id)
        self.assertTrue(self.registry.claim_run(self.job.id))
        self.registry.release_run(self.job.id, old)
        self.assertFalse(self.registry.claim_run(self.job.id))

    def test_a_claim_file_that_cannot_be_deleted_does_not_block(self):
        self.assertTrue(self.registry.claim_run(self.job.id))
        with mock.patch("pytb.runclaim.os.remove", side_effect=PermissionError(13, "open")):
            self.registry.release_run(self.job.id)
        self.assertTrue(self.registry.claim_run(self.job.id))

    def test_a_torn_claim_file_does_not_block(self):
        with open(self.registry._claims.path(self.job.id), "w") as handle:
            handle.write('{"pid": 1')
        self.assertTrue(self.registry.claim_run(self.job.id))

    def test_a_reused_pid_is_not_the_old_worker(self):
        me = os.getpid()
        self.assertTrue(pid_alive(me))
        if process_started(me) is None:
            self.skipTest("no process start times on this system")
        self.assertTrue(pid_alive(me, process_started(me)))
        self.assertFalse(pid_alive(me, "some other start"))

    def test_pid_alive_refuses_junk(self):
        for value in (None, "", 0, -5, "abc", _dead_pid()):
            self.assertFalse(pid_alive(value), value)

    # -- loading the registry -----------------------------------------------
    def test_a_live_worker_stays_running_when_a_second_server_loads(self):
        self._record(status="running", worker_pid=os.getpid(),
                     worker_started=process_started(os.getpid()))
        second = JobRegistry(self.dir)
        self.assertEqual(second.get(self.job.id).status, "running")
        self.assertEqual(self.registry.load_meta(self.job.id)["status"], "running")
        self.assertFalse(second.claim_run(self.job.id))

    def test_a_dead_worker_is_interrupted_and_resumable(self):
        self._record(status="running", worker_pid=_dead_pid())
        second = JobRegistry(self.dir)
        self.assertEqual(second.get(self.job.id).status, "interrupted")
        self.assertIsNone(self.registry.load_meta(self.job.id)["worker_pid"])
        self.assertTrue(second.claim_run(self.job.id))

    # -- the runner ----------------------------------------------------------
    def test_a_thread_run_holds_the_claim_until_it_ends(self):
        gate, runs = threading.Event(), []

        def fake(*_args, **_kwargs):
            runs.append(1)
            gate.wait(10)

        with mock.patch.object(runner, "_USE_PROCESS", False), \
                mock.patch.object(runner, "_run", fake):
            worker = runner.start_job(self.registry, self.job)
            with self.assertRaises(runner.RunAlreadyClaimed):
                runner.start_job(JobRegistry(self.dir), self.job)
            gate.set()
            worker.join(10)
        self.assertEqual(len(runs), 1)
        self.assertTrue(self.registry.claim_run(self.job.id))

    def test_a_worker_that_cannot_start_frees_the_job(self):
        self.assertTrue(self.registry.claim_run(self.job.id))
        with mock.patch.object(runner, "_USE_PROCESS", True), \
                mock.patch.object(multiprocessing.Process, "start",
                                  side_effect=OSError("no memory")):
            with self.assertRaises(OSError):
                runner.start_job(self.registry, self.job)
        self.assertTrue(self.registry.claim_run(self.job.id))

    def test_a_worker_that_dies_while_starting_frees_the_job(self):
        """The claim still names this (living) server at that moment."""
        self.assertTrue(self.registry.claim_run(self.job.id))
        claim = self.registry.claim_token(self.job.id)
        proc = _SPAWN.Process(target=_exit_at_once)
        proc.start()
        runner._release_when_dead(self.registry, self.job.id, proc, claim)
        self.assertTrue(self.registry.claim_run(self.job.id))

    def test_a_worker_whose_claim_was_taken_over_does_not_run(self):
        self.assertTrue(self.registry.claim_run(self.job.id))
        with mock.patch.object(runner, "_run") as run:
            with self.assertLogs(level="WARNING"):
                runner._run_proc(self.dir, self.job.id, {}, claim="an older claim")
        run.assert_not_called()
        self.assertFalse(JobRegistry(self.dir).claim_run(self.job.id))

    def test_a_real_worker_process_gives_the_claim_back(self):
        self.job.params = {"config_path": os.path.join(self.dir, "missing.yaml")}
        with mock.patch.object(runner, "_USE_PROCESS", True):
            worker = runner.start_job(self.registry, self.job)
            self.assertFalse(self.registry.claim_run(self.job.id))
            worker.join(60)
        self.assertEqual(self.registry.load_meta(self.job.id)["status"], "error")
        self.assertTrue(self._wait_until_free())

    def test_a_killed_worker_leaves_the_job_resumable(self):
        with mock.patch.object(runner, "_USE_PROCESS", True):
            worker = runner.start_job(self.registry, self.job)
        runner.request_hard_stop(self.job.id)
        worker.join(30)
        self.assertTrue(self._wait_until_free())


if __name__ == "__main__":
    unittest.main()
