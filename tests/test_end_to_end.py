"""Runs the real command against real, tiny processes."""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from context import SCRIPTS
from stopcrashing_lib.machine import take_sample


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.env = {**os.environ, "STOPCRASHING_HOME": self.home.name}

    def call(self, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "stopcrashing"), *args], env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)

    def submit(self, *args):
        return self.call("submit", *args).stdout.strip()

    def states(self, marker):
        """Whether each process carrying the marker in its command line is stopped."""
        rows = subprocess.run(["ps", "-axo", "pid=,args="], stdout=subprocess.PIPE, universal_newlines=True).stdout
        pids = [int(r.split()[0]) for r in rows.splitlines() if marker in r and "bash" not in r and "ps -axo" not in r]
        procs = take_sample().procs
        return [procs[p].stopped for p in pids if p in procs]

    def until(self, check, seconds=15):
        deadline = time.time() + seconds
        while not check() and time.time() < deadline:
            time.sleep(0.2)
        self.assertTrue(check())

    def test_exit_code_and_output_pass_through(self):
        done = self.call("run", "--", "bash", "-c", "echo hello; exit 3")
        self.assertEqual((done.stdout, done.returncode), ("hello\n", 3))

    def test_many_jobs_submitted_at_once_all_finish(self):
        jobs = [self.submit("--", "true") for _ in range(8)]
        done = self.call("wait", *jobs)
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_chain_stops_at_a_failure(self):
        first = self.submit("--", "false")
        second = self.submit("--after", first, "--", "echo", "never")
        self.assertIn("skipped", self.call("wait", second).stdout)

    def test_pause_resume_and_cancel_reach_child_processes(self):
        marker = "987.654"
        job = self.submit("--", "bash", "-c", f"sleep {marker} & sleep {marker} & wait")
        self.until(lambda: self.states(marker) == [False, False])
        self.call("pause", job)
        self.until(lambda: self.states(marker) == [True, True])
        self.call("resume", job)
        self.until(lambda: self.states(marker) == [False, False])
        self.call("cancel", job)
        self.until(lambda: self.states(marker) == [])

    def test_stopping_the_command_stops_the_job(self):
        marker = "876.543"
        runner = subprocess.Popen([sys.executable, str(SCRIPTS / "stopcrashing"), "run", "--", "sleep", marker],
                                  env=self.env, stderr=subprocess.DEVNULL)
        # One match is the runner itself, the other is the sleep it started.
        self.until(lambda: len(self.states(marker)) == 2)
        runner.send_signal(signal.SIGTERM)
        self.assertEqual(runner.wait(timeout=20), 130)
        self.assertEqual(self.states(marker), [])


if __name__ == "__main__":
    unittest.main()
