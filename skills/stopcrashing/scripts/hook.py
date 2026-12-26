"""Claude Code hook: sends heavy shell commands back to be run through stopcrashing.

Reads the tool call on stdin. Prints a denial with instructions, or nothing to let it through.
"""

import json
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from stopcrashing_lib import machine  # noqa: E402
from stopcrashing_lib.store import Store  # noqa: E402
from stopcrashing_lib.workloads import find_heavy  # noqa: E402

OFF = "STOPCRASHING=off"


def ready_to_open(app: str) -> bool:
    """True if room is already held for the app, or it is open and this only brings it forward."""
    if any(job.app == app for job in Store().open_jobs()):
        return True
    return any(app.lower() in machine.app_name(p.name).lower() for p in machine.take_sample().procs.values())


def objection(command: str) -> str:
    if OFF in command:
        return ""
    tool = shlex.quote(str(HERE / "stopcrashing"))
    jobs, apps = [], []
    for heavy in find_heavy(command):
        workload = heavy.workload
        if not workload.app:
            jobs.append(workload.name)
        elif not ready_to_open(workload.app):
            apps.append(workload.name)
    parts = []
    if jobs:
        parts.append(
            f"Heavy job found ({', '.join(dict.fromkeys(jobs))}). Run it through stopcrashing so it cannot overload "
            f"the machine: put `{tool} run --` directly in front of the heavy command, and set run_in_background. "
            f"For loops, pipes or && inside one job, use `{tool} run -- bash -c '...'`. "
            "Give separate jobs separate run commands so they can overlap.")
    for name in dict.fromkeys(apps):
        parts.append(f"{name} is a large app. First run `{tool} hold {shlex.quote(name)}`, then open it.")
    if parts:
        parts.append(f"Only if the user has said to skip stopcrashing, put {OFF} in front of the command instead.")
    return " ".join(parts)


def main() -> None:
    call = json.load(sys.stdin)
    if call.get("tool_name") != "Bash":
        return
    reason = objection(call.get("tool_input", {}).get("command", ""))
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))


if __name__ == "__main__":
    main()
