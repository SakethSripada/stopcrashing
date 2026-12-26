"""Decides what runs, what waits, and what has to give way.

plan() is the whole policy. It takes a reading of the machine and the open jobs
and returns what to do, without touching anything, so it can be tested directly.
tick() takes the reading, calls plan() and carries out the result.

Every waiting or running stopcrashing process calls tick() about once a second.
Whichever gets there first does the work for all of them.
"""

import json
import os
import signal
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from . import machine
from .machine import CRITICAL, GB, OK, Proc, Sample
from .store import (ACTIVE, CANCELLED, DONE, LOST, PAUSED, QUEUED, RUNNING, SKIPPED, STARTING,
                    Job, Store)

TICK_SECONDS = 1.0 if machine.IS_MAC else 0.5  # a reading costs 50 ms on macOS, 2 ms on Linux
READING_SECONDS = 5.0
PROVEN_AFTER = 5.0  # seconds a job must run before a guessed memory estimate is trusted
MEASURED_AFTER = 20.0  # seconds before a job's real CPU use replaces its estimate
CALM_BEFORE_RESUME = 8.0
KILL_AFTER = 10.0
JUMP_LIMIT = 600.0  # how long smaller jobs may keep going ahead of one that does not fit
MAX_PAUSES = 3
CPU_WINDOW = 0.8  # seconds between two readings for CPU use to mean anything
OVERLAP_AFTER = 20.0  # how long a job waits before it may squeeze in beside a single long one
APP_SETTLED = 600.0  # after this long, an app's real size says more than the guess
APP_GONE = 120.0  # an app closed for this long gets no more room held for it
NO_SWAP = 2 * GB  # with less room than this to swap, running out is sudden


@dataclass
class Limits:
    reserve: int  # memory kept free for the person using the machine
    cores: int
    gpu_slots: int = 1

    @classmethod
    def load(cls, store: Store, sample: Sample) -> "Limits":
        config = read_config(store)
        reserve = config.get("reserve_gb")
        return cls(
            reserve=int(reserve * GB if reserve is not None else
                        min(6 * GB, max(0.5 * GB, sample.total * 0.10))),
            cores=int(config.get("cores", sample.cores)),
            gpu_slots=int(config.get("gpu_slots", 1)),
        )


def read_config(store: Store) -> Dict[str, float]:
    """Optional settings. Raises ValueError if the file is not valid JSON."""
    text = machine.read(str(store.dir / "config.json"))
    return json.loads(text) if text.strip() else {}


@dataclass
class Plan:
    start: List[Job] = field(default_factory=list)
    pause: List[Tuple[Job, str]] = field(default_factory=list)
    resume: List[Job] = field(default_factory=list)
    stop: List[Job] = field(default_factory=list)  # out of options: end it to free its memory
    skip: List[Job] = field(default_factory=list)  # a job it depended on did not finish
    waiting: Dict[int, str] = field(default_factory=dict)


def gb(size: float) -> str:
    return f"{size / GB:.1f} GB"


def budget(job: Job, total: int) -> int:
    """Memory to set aside for a job. One that has only just started on a guess gets extra."""
    if job.app and job.active_seconds >= APP_SETTLED:
        return min(job.mem, int(job.mem_peak * 1.25))
    if job.measured or job.app or job.active_seconds >= PROVEN_AFTER:
        return job.mem
    return max(job.mem, total // 4)


def still_to_come(job: Job, total: int) -> int:
    """Memory a job is expected to claim but has not claimed yet."""
    return max(0, budget(job, total) - job.mem_now)


def cores_in_use(job: Job, now: float) -> float:
    if job.state == PAUSED:
        return 0.0
    if job.active_seconds >= MEASURED_AFTER:
        return max(job.cores_now, job.average_cores)
    return job.cores


def plan(sample: Sample, jobs: List[Job], limits: Limits, now: float,
         finished: Dict[int, str], last_guard: float, calm_since: float) -> Plan:
    """
    finished: state of each finished job that an open job waits for
    last_guard: when a job was last paused, resumed or stopped by the guard
    calm_since: when the machine last stopped being critical
    """
    result = Plan()
    # The person comes first. Room for an app they or Claude are opening is granted at
    # once, and the jobs work around it.
    result.start += [j for j in jobs if j.state == QUEUED and j.app]
    jobs = [j for j in jobs if j not in result.start]
    active = [j for j in jobs if j.state in ACTIVE and not j.stop_reason]
    running = [j for j in active if j.state in (STARTING, RUNNING) and not j.app]
    held = [j for j in active if j.state == PAUSED and j.paused_by != "user"]

    if sample.level == CRITICAL:
        _relieve(result, sample, jobs, running, held, now, last_guard)
        reason = f"the machine is critically low on {sample.problem}" if sample.problem != "heat" else \
            "the machine is overheating"
        for job in jobs:
            if job.state == QUEUED:
                result.waiting[job.id] = reason
        return result

    spoken_for = sum(still_to_come(j, sample.total) for j in active + result.start if j.paused_by != "user")
    headroom = sample.available - limits.reserve - spoken_for

    # Paused work goes first: it is part done and already holds memory.
    if held:
        calm = now - max(last_guard, calm_since) >= CALM_BEFORE_RESUME
        if calm and sample.problem != "disk":
            oldest = min(held, key=lambda j: (-j.priority, j.id))
            if not running or (sample.level == OK and headroom >= 0):
                result.resume.append(oldest)
        for job in jobs:
            if job.state == QUEUED:
                result.waiting[job.id] = "paused jobs go first"
        return result

    _admit(result, sample, jobs, active, running, limits, headroom, now, finished)
    return result


def _relieve(result: Plan, sample: Sample, jobs: List[Job], running: List[Job], held: List[Job],
             now: float, last_guard: float) -> None:
    """Pause jobs, newest and least important first. If that is not enough, stop one."""
    newest_first = sorted((j for j in running if j.state == RUNNING), key=lambda j: (j.priority, -j.id))
    if sample.problem == "disk":
        # Anything still writing makes it worse, and stopping jobs frees nothing.
        result.pause += [(j, "disk") for j in newest_first]
        return
    if any(j.stop_reason for j in jobs):
        return  # one is already on its way out; see what that frees
    since = now - last_guard
    if sample.problem == "heat":
        if newest_first and since >= 15:
            result.pause.append((newest_first[0], "heat"))
        return
    if sample.swap_room < NO_SWAP and len(newest_first) > 1:
        # There is no cushion, so there is no time to go one by one.
        result.pause += [(j, "memory") for j in newest_first[:-1]]
        return
    if newest_first:
        if newest_first[0].pauses >= MAX_PAUSES:
            result.stop.append(newest_first[0])
        elif since >= 2 or sample.swap_room < NO_SWAP:
            result.pause.append((newest_first[0], "memory"))
        return
    # Everything is paused. With swap the system can move that memory out if given time.
    # Without swap, waiting frees nothing.
    patience = 3 if sample.swap_room < NO_SWAP else 15
    holders = [j for j in held if j.mem_now > 0.1 * GB]
    if holders and since >= patience:
        result.stop.append(min(holders, key=lambda j: (j.priority, -j.mem_now)))


def _admit(result: Plan, sample: Sample, jobs: List[Job], active: List[Job], running: List[Job],
           limits: Limits, headroom: float, now: float, finished: Dict[int, str]) -> None:
    open_ids = {j.id for j in jobs}
    locks = {lock: j.id for j in active for lock in j.locks}
    gpu_users = [j.id for j in active if j.gpu]
    ours = sum(j.cores_now for j in active)
    # Our jobs run at low priority, so a little competition from other programs is fine.
    others = max(0.0, sum(p.cores for p in sample.procs.values()) - ours - 1)
    cores_free = limits.cores - others - sum(cores_in_use(j, now) for j in active)
    alone = not running
    # Behind one long job, a different kind of job should not wait for the end of it.
    # Two at once is safe on CPU, since they only share it, and may dip into the reserve.
    long_one = running[0] if len(running) == 1 and running[0].active_seconds >= OVERLAP_AFTER else None
    squeeze_room = headroom
    if long_one and sample.swap_room >= NO_SWAP:
        # By now its real size says more than a first guess does.
        likely = long_one.mem if long_one.measured else min(long_one.mem, int(long_one.mem_peak * 1.5))
        squeeze_room += limits.reserve + still_to_come(long_one, sample.total) - max(0, likely - long_one.mem_now)

    queue = sorted((j for j in jobs if j.state == QUEUED), key=lambda j: (-j.priority, j.id))
    for job in queue:
        bad = [i for i in job.after if i not in open_ids and finished.get(i) != DONE]
        if bad:
            result.skip.append(job)
            continue
        pending = [i for i in job.after if i in open_ids]
        busy = [f"{lock} (job {locks[lock]})" for lock in job.locks if lock in locks]
        if pending:
            result.waiting[job.id] = "job " + ", ".join(map(str, pending)) + " to finish"
            continue
        if busy:
            result.waiting[job.id] = "lock " + ", ".join(busy)
            continue

        blocker = ""
        cores = min(job.cores, limits.cores)
        squeeze = (long_one is not None and long_one.key != job.key and now - job.submitted >= OVERLAP_AFTER
                   and sample.problem in ("", "memory") and job.mem <= squeeze_room)
        if sample.problem == "disk":
            blocker = f"disk space, only {gb(sample.disk_free)} is free"
        elif job.gpu and len(gpu_users) >= limits.gpu_slots:
            blocker = f"the GPU (job {gpu_users[0]})"
        elif alone:
            blocker = _too_big_alone(sample, job, headroom, limits)
        elif squeeze:
            long_one = None
        elif sample.level != OK and not (sample.problem == "memory" and job.measured and job.mem <= headroom):
            blocker = f"other jobs, the machine is tight on {sample.problem} so they go one at a time"
        elif job.mem > headroom:
            blocker = f"memory, it needs {gb(job.mem)} and {gb(max(0, headroom))} is spare"
        elif cores > 1 and cores > cores_free + 0.5:
            blocker = f"CPU, it needs {cores:.0f} cores and {max(0, cores_free):.0f} are spare"

        if blocker:
            result.waiting[job.id] = blocker
            if now - job.submitted > JUMP_LIMIT:
                for later in queue[queue.index(job) + 1:]:
                    result.waiting.setdefault(later.id, f"job {job.id}, which has waited too long to be passed again")
                return
            continue

        result.start.append(job)
        headroom -= budget(job, sample.total)
        cores_free -= cores
        if job.gpu:
            gpu_users.append(job.id)
        locks.update({lock: job.id for lock in job.locks})
        alone = False


def _too_big_alone(sample: Sample, job: Job, headroom: float, limits: Limits) -> str:
    """With nothing else of ours running, a job may lean on swap, within reason.

    Refusing outright would leave a machine idle whenever other apps are open.
    """
    short = job.mem - (headroom + limits.reserve)
    if short <= 0:
        return ""
    if short <= sample.total / 2 and short + 5 * GB <= sample.swap_room:
        return ""
    apps = machine.by_app(sample.procs.values())[:3]
    named = ", ".join(f"{name} {gb(mem)}" for name, mem, _ in apps)
    return f"memory, it needs {gb(job.mem)} and only {gb(headroom + limits.reserve)} is free. Biggest users: {named}"


# --- Carrying it out -------------------------------------------------------


def tick(store: Store) -> Optional[Sample]:
    """Take a reading and act on it, unless another process just did."""
    started = time.time()
    with store.change():
        if 0 <= started - store.get_meta("tick", 0) < TICK_SECONDS * 0.9:
            return None
        store.set_meta("tick", started)

    sample = observe(store)
    now = sample.time
    signals: List[Tuple[int, int]] = []
    with store.change():
        _look_ahead(sample, store.get_meta("available"))
        store.set_meta("available", [now, sample.available])
        history = store.get_meta("cpu", [])
        if not history or now - history[-1]["time"] >= CPU_WINDOW:
            latest = {"time": now, "seconds": {p.pid: round(p.cpu_seconds, 2) for p in sample.procs.values()}}
            store.set_meta("cpu", history[-1:] + [latest])
        jobs = store.open_jobs()
        _update(store, sample, jobs, now, signals)
        jobs = [j for j in jobs if not j.finished]
        _apply(store, sample, jobs, now, signals)
        if jobs and now - store.get_meta("reading", 0) >= READING_SECONDS:
            store.set_meta("reading", now)
            store.add_reading(now, describe(sample, jobs))
    for pid, number in signals:
        try:
            os.kill(pid, number)
        except (ProcessLookupError, PermissionError):
            pass
    return sample


def _look_ahead(sample: Sample, last: Optional[List[float]]) -> None:
    """Without swap, act on where memory is heading. By the time it is low it can be too late."""
    if not last or sample.swap_room >= NO_SWAP or not 0.1 < sample.time - last[0] < 5:
        return
    falling = max(0.0, last[1] - sample.available) / (sample.time - last[0])
    if sample.available - falling * 1.5 < sample.total * 0.06:
        sample.pressure = CRITICAL


def observe(store: Store) -> Sample:
    """A reading with per-process CPU use, compared with the last one on record."""
    recent = [r for r in store.get_meta("cpu", []) if CPU_WINDOW <= time.time() - r["time"] < 30]
    if recent:
        before = recent[-1]
    else:
        first = machine.take_sample()
        before = {"time": first.time, "seconds": {str(p.pid): p.cpu_seconds for p in first.procs.values()}}
        time.sleep(0.3)
    sample = machine.take_sample()
    if os.getpid() not in sample.procs:
        # Acting on a missing process list would write off every job as lost.
        raise machine.Unreadable("the process list came back incomplete")
    machine.measure_cores(sample, {int(k): v for k, v in before["seconds"].items()}, before["time"])
    return sample


def describe(sample: Sample, jobs: List[Job]) -> Dict:
    return {
        "level": sample.level, "problem": sample.problem, "available": sample.available,
        "swap_used": sample.swap_used, "disk_free": sample.disk_free,
        "jobs": [[j.id, j.name, j.state, j.mem_now] for j in jobs if j.state in ACTIVE],
        "apps": [[name, mem] for name, mem, _ in machine.by_app(sample.procs.values())[:4]],
    }


def alive(sample: Sample, pid: int, start: str) -> bool:
    proc = sample.procs.get(pid)
    return proc is not None and proc.start == start


def members(sample: Sample, job: Job) -> List[Proc]:
    if not job.pid:
        return []
    if job.pid in sample.procs and not alive(sample, job.pid, job.pid_start):
        return []  # that pid now belongs to someone else
    return machine.family(sample.procs, job.pid)


def _update(store: Store, sample: Sample, jobs: List[Job], now: float, signals: List[Tuple[int, int]]) -> None:
    """Bring each job's record in line with what its processes are doing."""
    previous = store.get_meta("updated", now)
    store.set_meta("updated", now)
    elapsed = min(5.0, max(0.0, now - previous))
    for job in jobs:
        # The reading may be older than the job, so ask again before believing something is gone.
        supervised = alive(sample, job.supervisor, job.supervisor_start) or \
            not machine.is_gone(job.supervisor, job.supervisor_start)
        if job.state in (QUEUED, STARTING):
            if not supervised:
                job.state, job.ended = LOST, now
                store.save(job)
            continue

        procs = members(sample, job)
        if not supervised and machine.is_gone(job.pid, job.pid_start):
            job.state, job.ended = CANCELLED if job.stop_reason == "cancelled" else LOST, now
            store.save(job)
            continue
        counted = procs
        if job.app:
            counted = [p for p in sample.procs.values() if job.app.lower() in p.name.lower()]
        job.mem_now = sum(p.mem for p in counted)
        job.mem_peak = max(job.mem_peak, job.mem_now)
        job.cores_now = sum(p.cores for p in counted)
        if job.state == RUNNING:
            job.active_seconds += elapsed
            job.core_seconds += job.cores_now * elapsed

        if job.app and not job.stop_reason:
            if counted or not job.app_seen:
                job.app_seen = now
            elif now - job.app_seen > APP_GONE:
                request_stop(job, "app closed", now)

        if job.stop_reason:
            hard = now - job.stop_at > KILL_AFTER
            signals += [(p.pid, signal.SIGKILL if hard else signal.SIGTERM) for p in procs]
            signals += [(p.pid, signal.SIGCONT) for p in procs]
        elif job.state == PAUSED:
            signals += [(p.pid, signal.SIGSTOP) for p in procs if not p.stopped]
        else:
            signals += [(p.pid, signal.SIGCONT) for p in procs if p.stopped]
        store.save(job)


def _apply(store: Store, sample: Sample, jobs: List[Job], now: float, signals: List[Tuple[int, int]]) -> None:
    if sample.level == CRITICAL:
        store.set_meta("calm_since", now)
    # When one job outgrows its estimate, expect the same of the others like it.
    for job in jobs:
        if not job.app:
            job.mem = max([job.mem] + [j.mem_peak for j in jobs if j.key == job.key])
    open_ids = {j.id for j in jobs}
    wanted: Set[int] = {i for j in jobs for i in j.after if i not in open_ids}
    finished = {i: found.state for i in wanted for found in [store.get(i)] if found}
    decision = plan(sample, jobs, Limits.load(store, sample), now, finished,
                    store.get_meta("guard", 0), store.get_meta("calm_since", 0))

    for job in jobs:
        job.waiting_for = decision.waiting.get(job.id, "")
    for job in decision.start:
        job.state = STARTING
    for job in decision.skip:
        job.state, job.ended = SKIPPED, now
    for job, reason in decision.pause:
        pause(job, reason, now)
        signals += [(p.pid, signal.SIGSTOP) for p in members(sample, job)]
    for job in decision.resume:
        job.state, job.paused_by = RUNNING, ""
        signals += [(p.pid, signal.SIGCONT) for p in members(sample, job)]
    for job in decision.stop:
        request_stop(job, "memory", now)
    if decision.pause or decision.resume or decision.stop:
        store.set_meta("guard", now)
    for job in jobs:
        store.save(job)


def pause(job: Job, reason: str, now: float) -> None:
    job.state, job.paused_by, job.paused_at = PAUSED, reason, now
    if reason == "memory":
        job.pauses += 1


def request_stop(job: Job, reason: str, now: float) -> None:
    if job.state == QUEUED:
        job.state, job.ended, job.stop_reason = CANCELLED, now, reason
    elif not job.stop_reason:
        job.stop_reason, job.stop_at = reason, now
