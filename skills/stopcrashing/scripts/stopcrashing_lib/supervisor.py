"""Looks after one job from the queue to the end.

Each job has its own supervisor process, which waits for its turn, starts the
command, and records how it went. While it waits it also takes its share of
running the scheduler, so nothing else has to be installed or left running.
"""

import ctypes
import os
import resource
import signal
import sqlite3
import subprocess
import sys
import time
from typing import Callable, Dict, List, Optional

from . import machine
from .scheduler import TICK_SECONDS, read_config, request_stop, tick
from .store import (CANCELLED, DONE, FAILED, LOST, QUEUED, RUNNING, SKIPPED, STARTING, STOPPED,
                    Job, Store)

EXIT_STOPPED = 75  # ended by stopcrashing to protect the machine; safe to try again
EXIT_SKIPPED = 76  # never ran, because a job it depended on did not finish
EXIT_CANCELLED = 130

# Tools that read these will keep to the cores they were given.
CORE_SETTINGS = ("CARGO_BUILD_JOBS", "CMAKE_BUILD_PARALLEL_LEVEL", "GOMAXPROCS", "OMP_NUM_THREADS",
                 "RAYON_NUM_THREADS")


IOPOL_TYPE_DISK, IOPOL_SCOPE_PROCESS, IOPOL_UTILITY = 0, 0, 4
_set_disk_priority = ctypes.CDLL(None).setiopolicy_np if machine.IS_MAC else None


def say(message: str) -> None:
    try:
        print(f"stopcrashing: {message}", file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass  # whoever was reading has gone; the job still matters


def core_environment(cores: int) -> Dict[str, str]:
    settings = {name: str(cores) for name in CORE_SETTINGS if name not in os.environ}
    if "MAKEFLAGS" not in os.environ:
        settings["MAKEFLAGS"] = f"-j{cores}"
    return settings


def supervise(store: Store, job_id: int, argv: List[str], limit_cores: int = 0,
              log: Optional[str] = None) -> int:
    """Run a queued job and return the exit code to pass on."""
    interrupted: List[int] = []
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda received, frame: interrupted.append(received))

    child: Optional[subprocess.Popen] = None
    told = ""
    cancelled = False
    while True:
        if interrupted and not cancelled:
            cancelled = _try(lambda: _cancel(store, job_id))
        _try(lambda: tick(store))
        job = _load(store, job_id)
        if job is None:
            time.sleep(1)
            continue

        if child is None:
            if job.state == STARTING:
                try:
                    child = _launch(argv, job, store, limit_cores, log)
                except OSError as error:
                    say(f"could not start {argv[0]}: {error.strerror}")
                    _finish(store, job_id, 127)
                    return 127
                if told:
                    say(f"job {job.id} started")
            elif job.finished:
                return _explain(job)
            else:
                if job.waiting_for and _kind(job.waiting_for) != told:
                    told = _kind(job.waiting_for)
                    say(f"job {job.id} ({job.name}) is waiting for {job.waiting_for}")
                time.sleep(0.5)
            continue

        try:
            code = child.wait(timeout=TICK_SECONDS)
        except subprocess.TimeoutExpired:
            continue
        job = _finish(store, job_id, code)
        if job.state == QUEUED:
            say(f"job {job.id} used more memory than the machine had. It will run again when there is room")
            child, told = None, "retry"
            continue
        return _explain(job)


def _kind(reason: str) -> str:
    return reason.split(",")[0]


def _try(action: Callable[[], object]) -> bool:
    """The state file can be briefly locked, or the disk full. Keep looking after the job."""
    try:
        action()
        return True
    except (sqlite3.OperationalError, OSError, ValueError) as error:
        say(f"could not update state ({error}); trying again")
        return False


def _load(store: Store, job_id: int) -> Optional[Job]:
    try:
        return store.get(job_id)
    except sqlite3.OperationalError:
        return None


def _cancel(store: Store, job_id: int) -> None:
    with store.change():
        job = store.get(job_id)
        if job:
            request_stop(job, "cancelled", time.time())
            store.save(job)


def _step_aside(niceness: int) -> None:
    """Runs in the job just before it starts. Its children inherit both settings."""
    os.nice(niceness)
    if _set_disk_priority:
        # On macOS nice does not cover the disk. UTILITY gives way to anything in the foreground.
        _set_disk_priority(IOPOL_TYPE_DISK, IOPOL_SCOPE_PROCESS, IOPOL_UTILITY)


def _launch(argv: List[str], job: Job, store: Store, limit_cores: int, log: Optional[str]) -> subprocess.Popen:
    niceness = int(read_config(store).get("nice", 10))
    env = {**os.environ, "STOPCRASHING_JOB": str(job.id)}
    if limit_cores:
        env.update(core_environment(limit_cores))
    out = open(log, "ab") if log else None
    try:
        child = subprocess.Popen(
            argv, env=env, stdin=subprocess.DEVNULL if log else None,
            stdout=out, stderr=subprocess.STDOUT if log else None,
            start_new_session=True,  # gives the job its own process group
            preexec_fn=lambda: _step_aside(niceness),
        )
    finally:
        if out:
            out.close()
    start = machine.process_start(child.pid)

    def record() -> None:
        with store.change():
            current = store.get(job.id)
            assert current is not None
            current.pid, current.pid_start = child.pid, start
            current.state, current.started, current.waiting_for = RUNNING, time.time(), ""
            store.save(current)

    while not _try(record):
        time.sleep(1)
    return child


def _finish(store: Store, job_id: int, code: int) -> Job:
    finished: List[Job] = []

    def record() -> None:
        with store.change():
            job = store.get(job_id)
            assert job is not None
            job.ended, job.mem_now, job.cores_now = time.time(), 0, 0.0
            job.exit_code = code if code >= 0 else 128 - code
            job.mem_peak = max(job.mem_peak, _largest_child())
            if job.stop_reason and job.pid:
                _end_group(job.pid)
            if job.stop_reason == "memory" and job.retries > 0:
                _queue_again(store, job)
            elif job.stop_reason:
                job.state = STOPPED if job.stop_reason == "memory" else CANCELLED
            else:
                job.state = DONE if code == 0 else FAILED
            if not job.app and job.mem_peak and (code == 0 or job.mem_peak > job.mem):
                # A job that failed early says little, unless it already used more than expected.
                store.record_usage(job)
                for other in store.open_jobs():
                    if other.key == job.key and other.id != job.id and other.state == QUEUED and store.learn(other):
                        store.save(other)
            store.save(job)
            store.prune()
            store.wake()
            finished[:] = [job]

    while not _try(record):
        time.sleep(1)
    return finished[0]


def _largest_child() -> int:
    """The kernel's own peak for the biggest process, in case it came and went between readings."""
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return peak if machine.IS_MAC else peak * 1024


def _end_group(pgid: int) -> None:
    """The main process is gone. End any helpers it left in its group."""
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _queue_again(store: Store, job: Job) -> None:
    total = machine.take_sample().total
    job.mem = max(job.mem, min(int(job.mem_peak * 1.25), int(total * 0.8)))
    job.source = "last attempt"
    job.retries -= 1
    job.state, job.stop_reason, job.stop_at, job.paused_by = QUEUED, "", 0.0, ""
    job.pid, job.pid_start, job.pauses, job.mem_peak = 0, "", 0, 0
    job.active_seconds = job.core_seconds = 0.0


def _explain(job: Job) -> int:
    peak = f"peak memory {job.mem_peak / machine.GB:.1f} GB"
    if job.state == STOPPED:
        say(f"job {job.id} was stopped to keep the machine up. It had reached {peak}. "
            "Make it smaller before running it again")
        return EXIT_STOPPED
    if job.state == SKIPPED:
        say(f"job {job.id} did not run, because a job it depends on did not finish")
        return EXIT_SKIPPED
    if job.state == CANCELLED:
        say(f"job {job.id} was cancelled")
        return EXIT_CANCELLED
    if job.state == LOST:
        say(f"job {job.id} was lost before it finished")
        return EXIT_STOPPED
    waited = max(0, job.started - job.submitted)
    say(f"job {job.id} {job.state} in {job.ended - job.started:.0f}s after waiting {waited:.0f}s, "
        f"{peak}, {job.average_cores:.1f} cores on average")
    return job.exit_code or 0


def detach(work: Callable[[], None]) -> None:
    """Run work in a process that outlives this one."""
    if os.fork():
        os.wait()
        return
    os.setsid()
    if os.fork():
        os._exit(0)
    null = os.open(os.devnull, os.O_RDWR)
    for stream in (0, 1, 2):
        os.dup2(null, stream)
    code = 1
    try:
        work()
        code = 0
    finally:
        os._exit(code)
