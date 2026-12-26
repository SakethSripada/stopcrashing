"""The stopcrashing command."""

import argparse
import json
import os
import re
import shlex
import shutil
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import List, Optional, Tuple

from . import machine, scheduler
from .machine import GB, Sample
from .scheduler import gb
from .store import ACTIVE, DONE, PAUSED, QUEUED, RUNNING, STARTING, Job, Store
from .supervisor import EXIT_STOPPED, detach, say, supervise
from .workloads import ALL, desktop_app, match_argv

HOLD_START_LIMIT = 540  # below the 10 minutes Claude's shell allows


def main(args: Optional[List[str]] = None) -> int:
    args = sys.argv[1:] if args is None else args
    command: List[str] = []
    if "--" in args:
        split = args.index("--")
        args, command = args[:split], args[split + 1:]
    options = _parser().parse_args(args)
    options.argv = command
    try:
        store = Store()
        scheduler.read_config(store)
    except json.JSONDecodeError as error:
        sys.exit(f"stopcrashing: {Path(store.dir) / 'config.json'} is not valid JSON: {error}")
    except OSError as error:
        sys.exit(f"stopcrashing: cannot write to its state folder: {error}. "
                 "If this is a sandbox, allow writes to ~/.stopcrashing or set STOPCRASHING_HOME")
    try:
        return options.do(store, options)
    except KeyboardInterrupt:
        return 130
    except machine.Unreadable as error:
        sys.exit(f"stopcrashing: could not read the machine: {error}")
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
        return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stopcrashing", description="Runs heavy jobs as fast as the machine can take them, and no faster.")
    commands = parser.add_subparsers(dest="which", metavar="COMMAND", required=True)

    def add(name: str, function, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.set_defaults(do=function)
        return sub

    for name, function, text in [
        ("run", run, "queue a command, run it when there is room, and wait for it"),
        ("submit", submit, "queue a command in the background and print its job number"),
    ]:
        sub = add(name, function, text)
        sub.usage = f"stopcrashing {name} [options] -- COMMAND [ARGS...]"
        sub.add_argument("--name", help="jobs with the same name share a usage history")
        sub.add_argument("--mem", type=float, metavar="GB", help="memory you expect it to need")
        sub.add_argument("--cores", type=int, metavar="N", help="limit it to about this many cores")
        sub.add_argument("--gpu", action="store_true", default=None, help="it uses the GPU; these run one at a time")
        sub.add_argument("--no-gpu", dest="gpu", action="store_false", help="it does not use the GPU")
        sub.add_argument("--lock", action="append", default=[], metavar="NAME",
                         help="never run at the same time as another job with this lock")
        sub.add_argument("--after", action="append", default=[], type=int, metavar="JOB",
                         help="run only once this job has succeeded")
        sub.add_argument("--priority", choices=("low", "normal", "high"), default="normal")
        sub.add_argument("--retry", type=int, default=0, metavar="N",
                         help="run it again if it had to be stopped for memory; only for commands safe to repeat")

    sub = add("status", status, "show the machine, the jobs, and what is using memory")
    sub.add_argument("--json", action="store_true")
    sub = add("watch", watch, "status, refreshed until you press Ctrl-C")
    sub.add_argument("--every", type=float, default=2, metavar="SECONDS")

    sub = add("wait", wait, "wait for jobs to finish")
    sub.add_argument("jobs", nargs="+", type=int)
    sub.add_argument("--timeout", type=float, metavar="SECONDS")
    sub = add("logs", logs, "print the output of a submitted job")
    sub.add_argument("job", type=int)
    sub.add_argument("--lines", type=int, default=40)
    for name, function, text in [
        ("cancel", cancel, "stop jobs, or take them out of the queue"),
        ("pause", pause, "freeze running jobs where they are"),
        ("resume", resume, "let jobs you paused continue"),
    ]:
        add(name, function, text).add_argument("jobs", nargs="+", type=int)
    sub = add("priority", priority, "change a job's place in the queue")
    sub.add_argument("job", type=int)
    sub.add_argument("level", choices=("low", "normal", "high"))

    sub = add("hold", hold, "keep room for a desktop app that is about to open or grow")
    sub.add_argument("app", help='for example "Roblox Studio"')
    sub.add_argument("--mem", type=float, metavar="GB", help="the most memory you expect it to reach")
    sub.add_argument("--gpu", action="store_true", help="also keep GPU jobs from running meanwhile")
    sub.add_argument("--minutes", type=float, default=720, help="give the room back after this long, even if the app is still open")
    sub = add("release", release, "give back the room held for an app")
    sub.add_argument("app")

    sub = add("history", history, "list finished jobs and what they used")
    sub.add_argument("--limit", type=int, default=20)
    add("report", report, "what was going on before the last restart")
    return parser


# --- Starting jobs ---------------------------------------------------------


def run(store: Store, options: argparse.Namespace) -> int:
    job = _new_job(store, options)
    with store.change():
        store.add(job)
    return supervise(store, job.id, options.argv, options.cores or 0)


def submit(store: Store, options: argparse.Namespace) -> int:
    job = _new_job(store, options)
    job_id = _submit(store, job, options.argv, options.cores or 0)
    print(job_id)
    say(f"job {job_id} ({job.name}) queued, expecting {gb(job.mem)} and {job.cores:.0f} cores ({job.source}). "
        f"Output: {store.get(job_id).log}")
    return 0


def _submit(store: Store, job: Job, argv: List[str], cores: int) -> int:
    """Hand the job to a detached supervisor, which reports its number back through a pipe."""
    store.db.close()  # an SQLite connection must not be carried across a fork
    reader, writer = os.pipe()

    def work() -> None:
        os.close(reader)
        mine = Store()
        job.supervisor, job.supervisor_start = os.getpid(), machine.process_start(os.getpid())
        with mine.change():
            mine.add(job)
            job.log = str(mine.dir / "logs" / f"{job.id}.log")
            mine.save(job)
        os.write(writer, str(job.id).encode())
        os.close(writer)
        supervise(mine, job.id, argv, cores, job.log)

    detach(work)
    os.close(writer)
    with os.fdopen(reader) as pipe:
        answer = pipe.read()
    if not answer:
        sys.exit("stopcrashing: the job could not be queued")
    store.__init__()  # reopen
    return int(answer)


def _new_job(store: Store, options: argparse.Namespace) -> Job:
    argv = options.argv
    if not argv:
        sys.exit("stopcrashing: put the command after --, for example: stopcrashing run -- npm run build")
    if len(argv) == 1 and " " in argv[0] and not shutil.which(argv[0]):
        sys.exit("stopcrashing: that is one quoted string. For shell syntax use: -- bash -c '...'")
    for job_id in options.after:
        if not store.get(job_id):
            sys.exit(f"stopcrashing: there is no job {job_id} to run after")

    total, machine_cores = _size(store)
    guess = match_argv(argv)
    name = options.name or (guess.name if guess else os.path.basename(argv[0]))
    if guess:
        # A guess should never keep a small machine from trying at all.
        mem, source = min(guess.mem_gb * GB, total * 0.6), "typical for this tool"
        cores = machine_cores if guess.cores == ALL else guess.cores
    else:
        mem, cores, source = min(1.5 * GB, total * 0.4), 2, "a guess"
    asked = int((options.mem or 0) * GB)
    job = Job(
        command=shlex.join(argv), cwd=os.getcwd(), name=name, key=f"{name}:{os.getcwd()}",
        submitted=time.time(), supervisor=os.getpid(), supervisor_start=machine.process_start(os.getpid()),
        mem=asked or int(mem), cores=min(options.cores or cores, machine_cores),
        source="as given" if asked else source, asked_mem=asked, asked_cores=options.cores or 0,
        gpu=options.gpu if options.gpu is not None else bool(guess and guess.gpu),
        locks=options.lock, after=options.after, retries=options.retry,
        priority={"low": -1, "normal": 0, "high": 1}[options.priority],
    )
    store.learn(job)
    if asked > total:
        sys.exit(f"stopcrashing: this needs {gb(asked)} and the machine has {gb(total)}. "
                 "Split it up or lower its settings")
    return job


def _size(store: Store) -> Tuple[int, int]:
    sample = machine.take_sample()
    return sample.total, scheduler.Limits.load(store, sample).cores


# --- Looking ---------------------------------------------------------------


def _look(store: Store) -> Sample:
    return scheduler.tick(store) or scheduler.observe(store)


def status(store: Store, options: argparse.Namespace) -> int:
    sample = _look(store)
    jobs = store.open_jobs()
    if options.json:
        limits = scheduler.Limits.load(store, sample)
        data = {k: v for k, v in asdict(sample).items() if k != "procs"}
        data.update(level=sample.level, problem=sample.problem, reserve=limits.reserve,
                    apps=[dict(name=n, mem=m, cores=round(c, 2))
                          for n, m, c in machine.by_app(sample.procs.values())[:10]],
                    jobs=[asdict(j) for j in jobs])
        print(json.dumps(data, indent=2))
        return 0
    print(_status_text(store, sample, jobs))
    return 0


def _status_text(store: Store, sample: Sample, jobs: List[Job]) -> str:
    limits = scheduler.Limits.load(store, sample)
    headline = {
        "ok": "OK. There is room for more work",
        "tight": f"TIGHT on {sample.problem}. Heavy jobs go one at a time" if sample.problem != "disk"
                 else "TIGHT on disk. No new jobs will start",
        "critical": f"CRITICAL: {sample.problem}. Jobs are being paused",
    }[sample.level]
    busy = sum(p.cores for p in sample.procs.values())
    lines = [
        headline,
        f"  memory  {gb(sample.available)} available of {gb(sample.total)}, {gb(limits.reserve)} kept free for you",
        f"  swap    {gb(sample.swap_used)} used",
        f"  cpu     {busy:.1f} of {sample.cores} cores busy",
        f"  disk    {gb(sample.disk_free)} free",
    ]
    if sample.heat != "ok":
        lines.append(f"  heat    {'overheating' if sample.heat == 'critical' else 'running hot'}")

    active = [j for j in jobs if j.state in ACTIVE]
    waiting = sorted((j for j in jobs if j.state == QUEUED), key=lambda j: (-j.priority, j.id))
    lines += ["", "Jobs"] if jobs else ["", "No jobs running or waiting"]
    for job in active:
        if job.app:
            note = f"holding {gb(job.mem)} for it, using {gb(job.mem_now)}"
        elif job.stop_reason:
            note = "stopping"
        elif job.state == PAUSED:
            note = f"paused by {'you' if job.paused_by == 'user' else 'the ' + job.paused_by + ' guard'}, " \
                   f"holding {gb(job.mem_now)}"
        elif job.state == STARTING:
            note = "starting"
        else:
            note = f"running {_span(time.time() - job.started)}, {gb(job.mem_now)} of {gb(job.mem)} expected, " \
                   f"{job.cores_now:.1f} cores"
            past = store.past_usage(job.key)
            if past:
                note += f", usually takes {_span(past['seconds'])}"
        lines.append(f"  {job.id:<4} {_short(job.name, 26):<26} {note}")
    for job in waiting:
        lines.append(f"  {job.id:<4} {_short(job.name, 26):<26} waiting for {job.waiting_for or 'its turn'}")

    mine = {p.pid for j in active if not j.app for p in scheduler.members(sample, j)}
    others = machine.by_app(p for p in sample.procs.values() if p.pid not in mine)
    lines += ["", "Biggest users outside these jobs"]
    lines += [f"  {gb(mem):>8}  {cores:4.1f} cores  {name}" for name, mem, cores in others[:6]]
    return "\n".join(lines)


def _short(text: str, width: int) -> str:
    return text if len(text) <= width else text[:width - 1] + "…"


def _span(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"


def watch(store: Store, options: argparse.Namespace) -> int:
    while True:
        text = _status_text(store, _look(store), store.open_jobs())
        print("\033[H\033[2J" + text, flush=True)
        time.sleep(max(1, options.every))


def history(store: Store, options: argparse.Namespace) -> int:
    for job in store.recent(options.limit):
        took = _span(job.ended - job.started) if job.started else "-"
        waited = _span((job.started or job.ended) - job.submitted)
        print(f"{job.id:<5} {job.state:<10} {_short(job.name, 26):<26} took {took:<7} waited {waited:<7} "
              f"peak {gb(job.mem_peak):<8} {job.average_cores:.1f} cores")
    return 0


def report(store: Store, options: argparse.Namespace) -> int:
    """Readings are kept while jobs run, so after a crash the last few minutes are still here."""
    booted = machine.boot_time()
    print(f"Last restart: {time.strftime('%Y-%m-%d %H:%M', time.localtime(booted))}")
    readings = store.readings(booted - 1800, booted)
    if not readings:
        print("No stopcrashing jobs were running in the 30 minutes before it.")
    for item in readings[-24:]:
        jobs = ", ".join(f"{name} {gb(mem)}" + (" (paused)" if state == PAUSED else "")
                         for _, name, state, mem in item["jobs"]) or "no jobs running"
        apps = ", ".join(f"{name} {gb(mem)}" for name, mem in item["apps"][:3])
        level = item["level"] + (f" ({item['problem']})" if item["problem"] else "")
        print(f"  {time.strftime('%H:%M:%S', time.localtime(item['time']))}  {level}, "
              f"{gb(item['available'])} available, swap {gb(item['swap_used'])}, disk {gb(item['disk_free'])}")
        print(f"            jobs: {jobs}\n            largest: {apps}")
    files = _crash_files(time.time() - 14 * 86400)
    if files:
        print("\nCrash and out-of-memory reports from the last two weeks:")
        for path in files[:10]:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime))
            print(f"  {when}  {path}")
    return 0


def _crash_files(since: float) -> List[Path]:
    wanted = re.compile(r"\.panic$|^JetsamEvent|^panic-|^ResetCounter|shutdown_?stall", re.I)
    found = []
    for folder in (Path("/Library/Logs/DiagnosticReports"), Path.home() / "Library/Logs/DiagnosticReports"):
        try:
            found += [p for p in folder.iterdir() if wanted.search(p.name) and p.stat().st_mtime > since]
        except OSError:
            continue
    return sorted(found, key=lambda p: -p.stat().st_mtime)


# --- Managing jobs ---------------------------------------------------------


def _need(store: Store, job_id: int) -> Job:
    job = store.get(job_id)
    if job is None:
        sys.exit(f"stopcrashing: there is no job {job_id}")
    return job


def wait(store: Store, options: argparse.Namespace) -> int:
    deadline = time.time() + options.timeout if options.timeout else None
    pending = [_need(store, i).id for i in options.jobs]
    worst = 0
    while pending:
        scheduler.tick(store)
        for job_id in list(pending):
            job = _need(store, job_id)
            if job.finished:
                pending.remove(job_id)
                code = job.exit_code if job.exit_code is not None else EXIT_STOPPED
                worst = worst or (0 if job.state == DONE else code or EXIT_STOPPED)
                print(f"job {job.id} ({job.name}) {job.state}, exit code {job.exit_code}, "
                      f"peak {gb(job.mem_peak)}, log {job.log or 'none'}", flush=True)
        if pending and deadline and time.time() > deadline:
            print(f"still going: {', '.join(map(str, pending))}")
            return 124
        if pending:
            time.sleep(1)
    return worst


def logs(store: Store, options: argparse.Namespace) -> int:
    job = _need(store, options.job)
    if not job.log:
        sys.exit("stopcrashing: this job was started with run, so its output went to whoever ran it")
    lines = machine.read(job.log).splitlines()
    print("\n".join(lines[-options.lines:]))
    return 0


def cancel(store: Store, options: argparse.Namespace) -> int:
    for job_id in options.jobs:
        _need(store, job_id)
        with store.change():
            job = _need(store, job_id)
            if job.finished:
                print(f"job {job_id} had already finished")
                continue
            scheduler.request_stop(job, "cancelled", time.time())
            store.save(job)
        print(f"job {job_id} cancelled")
    _settle(store)
    return 0


def pause(store: Store, options: argparse.Namespace) -> int:
    return _switch(store, options.jobs, RUNNING, "pause")


def resume(store: Store, options: argparse.Namespace) -> int:
    return _switch(store, options.jobs, PAUSED, "resume")


def _switch(store: Store, job_ids: List[int], expected: str, verb: str) -> int:
    failed = 0
    for job_id in job_ids:
        with store.change():
            job = _need(store, job_id)
            if job.state != expected or job.app:
                print(f"job {job_id} is {job.state}, so there is nothing to {verb}")
                failed = 1
                continue
            if verb == "pause":
                scheduler.pause(job, "user", time.time())
            else:
                # Hand it to the scheduler, which lets it go when there is room.
                job.paused_by = "memory"
            store.save(job)
        print(f"job {job_id} paused" if verb == "pause" else f"job {job_id} will continue as soon as there is room")
    _settle(store)
    return failed


def _settle(store: Store) -> None:
    """Have the change take effect now rather than at the next tick."""
    time.sleep(1)
    scheduler.tick(store)


def priority(store: Store, options: argparse.Namespace) -> int:
    with store.change():
        job = _need(store, options.job)
        job.priority = {"low": -1, "normal": 0, "high": 1}[options.level]
        store.save(job)
    print(f"job {job.id} is now {options.level} priority")
    return 0


# --- Desktop apps ----------------------------------------------------------


def hold(store: Store, options: argparse.Namespace) -> int:
    """A hold is a job that only sleeps. The scheduler counts the app's memory toward it."""
    known = desktop_app(options.app)
    pattern = known.app if known else options.app
    existing = _find_hold(store, pattern)
    if existing:
        print(f"already holding {gb(existing.mem)} for {existing.name} (job {existing.id})")
        return 0
    mem = (options.mem or (known.mem_gb if known else 3.0)) * GB
    job = Job(
        command=f"hold {options.app}", cwd=os.getcwd(), name=known.name if known else options.app,
        key="hold", submitted=time.time(), supervisor=0, supervisor_start="",
        mem=int(mem), cores=0, source="as given", gpu=options.gpu, app=pattern,
    )
    job_id = _submit(store, job, ["sleep", str(int(options.minutes * 60))], 0)
    deadline, told = time.time() + HOLD_START_LIMIT, ""
    while time.time() < deadline:
        scheduler.tick(store)
        current = _need(store, job_id)
        if current.state == RUNNING:
            print(f"holding {gb(current.mem)} for {current.name} (job {job_id}). It is safe to open it now")
            return 0
        if current.finished:
            sys.exit(f"stopcrashing: the hold ended before it began ({current.state})")
        if current.waiting_for and current.waiting_for.split(",")[0] != told:
            told = current.waiting_for.split(",")[0]
            say(f"waiting for {current.waiting_for}")
        time.sleep(1)
    print(f"no room for {options.app} yet. Job {job_id} is still in the queue")
    return 124


def _find_hold(store: Store, pattern: str) -> Optional[Job]:
    return next((j for j in store.open_jobs() if j.app.lower() == pattern.lower() and not j.stop_reason), None)


def release(store: Store, options: argparse.Namespace) -> int:
    known = desktop_app(options.app)
    job = _find_hold(store, known.app if known else options.app)
    if not job:
        print(f"nothing is held for {options.app}")
        return 0
    options.jobs = [job.id]
    return cancel(store, options)
