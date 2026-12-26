import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from context import SCRIPTS
from stopcrashing_lib.store import DONE, Job, Store
from stopcrashing_lib.workloads import PROGRAMS


def hook(command, tool="Bash", home=None, cwd="/"):
    with tempfile.TemporaryDirectory() as fresh:
        done = subprocess.run(
            ["sh", str(SCRIPTS / "hook.sh")],
            input=json.dumps({"tool_name": tool, "cwd": cwd, "tool_input": {"command": command}}),
            stdout=subprocess.PIPE, universal_newlines=True, check=True,
            env={**os.environ, "STOPCRASHING_HOME": home or fresh})
    return json.loads(done.stdout)["hookSpecificOutput"] if done.stdout else None


class Hook(unittest.TestCase):
    def test_sends_heavy_commands_back_with_instructions(self):
        answer = hook("cd app && cargo build --release")
        self.assertEqual(answer["permissionDecision"], "deny")
        self.assertIn("cargo", answer["permissionDecisionReason"])
        self.assertIn("stopcrashing run --", answer["permissionDecisionReason"].replace("'", ""))

    def test_lets_everything_else_through(self):
        for command in ["git status", f"'{SCRIPTS}/stopcrashing' run -- cargo build", "STOPCRASHING=off cargo build"]:
            self.assertIsNone(hook(command))
        self.assertIsNone(hook("cargo build", tool="Read"))

    def test_quick_filter_knows_every_heavy_program(self):
        words = (SCRIPTS / "heavy-words.txt").read_text().split()
        for program in PROGRAMS:
            self.assertTrue(any(word in program for word in words), f"add {program} to heavy-words.txt")

    def test_a_command_known_to_be_small_is_left_alone(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, STOPCRASHING_HOME=home):
                store = Store()
                for peak in (100, 120):
                    self.assertIsNotNone(hook("npm test", home=home))
                    store.add(Job(command="npm test", cwd="/", name="t", key="t", submitted=0, supervisor=0,
                                  supervisor_start="", mem=0, cores=1, source="", state=DONE, started=1, ended=4,
                                  mem_peak=peak * 1024 ** 2))
            self.assertIsNone(hook("npm test", home=home))
            self.assertIsNotNone(hook("npm test", home=home, cwd="/elsewhere"))

    def test_a_broken_state_folder_never_blocks_work(self):
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, "state.db"), "w") as f:
                f.write("this is not a database, just noise " * 100)
            self.assertIsNotNone(hook("cargo build", home=home))
            self.assertTrue(os.path.exists(os.path.join(home, "state.damaged")))


if __name__ == "__main__":
    unittest.main()
