"""Runs the same batch of jobs in different ways and prints how each went.

Meant for a container with a small memory limit, where running out is real but
cannot hurt the machine: see run.sh.
"""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent.parent / "skills" / "stopcrashing" / "scripts" / "stopcrashing"
JOBS, MEGABYTES, SECONDS = 8, 500, 5


def killed_by_kernel() -> int:
    match = re.search(r"^oom_kill (\d+)", Path("/sys/fs/cgroup/memory.events").read_text(), re.M)
    return int(match.group(1)) if match else 0


def batch(label: str, prefix: list, at_once: bool) -> None:
    os.environ["STOPCRASHING_HOME"] = f"/tmp/{label.replace(' ', '-')}"
    command = prefix + [sys.executable, str(HERE / "worker.py"), str(MEGABYTES), str(SECONDS)]
    before, start = killed_by_kernel(), time.time()
    codes = []
    if at_once:
        started = [subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(JOBS)]
        codes = [p.wait() for p in started]
    else:
        codes = [subprocess.call(command, stdout=subprocess.DEVNULL) for _ in range(JOBS)]
    print(f"{label:<16} {codes.count(0)}/{JOBS} finished   {killed_by_kernel() - before} killed by the kernel   "
          f"{time.time() - start:.0f}s", flush=True)
    if prefix:
        subprocess.call([str(TOOL), "history"])


MANAGED = [str(TOOL), "run", "--name", "worker"]
PARTS = {
    "all": lambda: batch("all at once", [], True),
    "serial": lambda: batch("one at a time", [], False),
    "managed": lambda: batch("stopcrashing", MANAGED + ["--"], True),
    # Told each job needs a fifth of what it really does, so too many start and the guard has to step in.
    "wrong": lambda: batch("wrong estimate", MANAGED + ["--mem", "0.1", "--cores", "1", "--retry", "2", "--"], True),
}

if __name__ == "__main__":
    for part in sys.argv[1:] or PARTS:
        PARTS[part]()
