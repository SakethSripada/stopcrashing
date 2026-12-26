import json
import os
import subprocess
import sys
import tempfile
import unittest

from context import SCRIPTS


def hook(command, tool="Bash"):
    with tempfile.TemporaryDirectory() as home:
        done = subprocess.run(
            [sys.executable, str(SCRIPTS / "hook.py")],
            input=json.dumps({"tool_name": tool, "tool_input": {"command": command}}),
            stdout=subprocess.PIPE, universal_newlines=True, check=True,
            env={**os.environ, "STOPCRASHING_HOME": home})
    return json.loads(done.stdout)["hookSpecificOutput"] if done.stdout else None


class Hook(unittest.TestCase):
    def test_sends_heavy_commands_back_with_instructions(self):
        answer = hook("cd app && cargo build --release")
        self.assertEqual(answer["permissionDecision"], "deny")
        self.assertIn("cargo", answer["permissionDecisionReason"])
        self.assertIn("stopcrashing run --", answer["permissionDecisionReason"].replace("'", ""))

    def test_asks_for_room_before_opening_a_large_app(self):
        self.assertIn("hold", hook("open -a UnrealEditor")["permissionDecisionReason"])

    def test_lets_everything_else_through(self):
        for command in ["git status", f"'{SCRIPTS}/stopcrashing' run -- cargo build", "STOPCRASHING=off cargo build"]:
            self.assertIsNone(hook(command))
        self.assertIsNone(hook("cargo build", tool="Read"))


if __name__ == "__main__":
    unittest.main()
