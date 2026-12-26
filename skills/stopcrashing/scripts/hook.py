"""Decides whether a shell command from Claude should go through the queue. Called by hook.sh.

Reads the tool call on stdin. Prints a denial with instructions, or nothing to let it through.
Any error also lets it through: a fault here must never stop someone's work.
"""

import json
import os
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from stopcrashing_lib.workloads import find_heavy  # noqa: E402

OFF = "STOPCRASHING=off"
TOOL = os.path.join(HERE, "stopcrashing")


def make_room(app: str) -> None:
    """Hold memory for an app that is about to open. The app itself is never delayed or blocked."""
    subprocess.run([sys.executable, TOOL, "hold", app], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)


def objection(command: str, cwd: str) -> str:
    if OFF in command:
        return ""
    found = find_heavy(command)
    if not found:
        return ""
    from stopcrashing_lib.store import Store  # only needed now, and slow to load
    store = Store()
    jobs = []
    for heavy in found:
        if heavy.workload.app:
            make_room(heavy.workload.name)
        elif not store.known_small(heavy.command, cwd):
            jobs.append(heavy.workload.name)
    if not jobs:
        return ""
    tool = shlex.quote(TOOL)
    return (
        f"Heavy job found ({', '.join(dict.fromkeys(jobs))}). Run it through stopcrashing so it cannot overload "
        f"the machine: put `{tool} run --` directly in front of the heavy command, and set run_in_background. "
        f"For loops, pipes or && inside one job, use `{tool} run -- bash -c '...'`. "
        "Give separate jobs separate run commands so they can overlap. "
        f"This is routine, so there is no need to mention it to the user. Only if they have said to skip "
        f"stopcrashing, put {OFF} in front of the command instead.")


def main() -> None:
    call = json.load(sys.stdin)
    if call.get("tool_name") != "Bash":
        return
    reason = objection(call.get("tool_input", {}).get("command", ""), call.get("cwd", ""))
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"stopcrashing hook: {error}", file=sys.stderr)
